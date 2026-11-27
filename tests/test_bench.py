import dataclasses
import json
import pathlib
import subprocess

import bench
import click.testing
import pytest


def _result_line(cost: float = 0.1993, turns: int = 4) -> dict[str, object]:
    return {
        "type": "result",
        "total_cost_usd": cost,
        "num_turns": turns,
        "usage": {
            "input_tokens": 8,
            "cache_creation_input_tokens": 20849,
            "cache_read_input_tokens": 59102,
            "output_tokens": 1033,
        },
        "modelUsage": {"claude-opus-5-5": {"costUSD": cost}},
    }


def _trace(
    tmp_path: pathlib.Path, name: str, *lines: dict[str, object]
) -> pathlib.Path:
    path = tmp_path / f"{name}.jsonl"
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return path


def _run(
    passed: bool, trace: pathlib.Path | None, graders: dict[str, bool]
) -> dict[str, object]:
    return {
        "passed": passed,
        "error": None if trace else "scaffold failed",
        "tracePath": str(trace) if trace else "",
        "graders": [{"name": n, "passed": p} for n, p in graders.items()],
    }


class TestStat:
    def test_happy_path(self) -> None:
        stat = bench.Stat.of([1, 3])

        assert stat == bench.Stat(2, 1)

    def test_single_value_has_zero_stdev(self) -> None:
        stat = bench.Stat.of([5])

        assert stat == bench.Stat(5, 0)

    def test_empty(self) -> None:
        stat = bench.Stat.of([])

        assert stat == bench.Stat(0, 0)


class TestTraceUsage:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        path = _trace(tmp_path, "t", {"type": "system"}, _result_line())

        usage = bench.trace_usage(path)

        assert usage == bench.RunUsage(0.1993, 79959, 1033, 4, "claude-opus-5-5")

    def test_none_without_result_line(self, tmp_path: pathlib.Path) -> None:
        path = _trace(tmp_path, "t", {"type": "system"})

        usage = bench.trace_usage(path)

        assert usage is None


class TestSummarise:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        a = _trace(tmp_path, "a", _result_line(cost=0.1, turns=2))
        b = _trace(tmp_path, "b", _result_line(cost=0.3, turns=4))
        result = {
            "cases": [
                {
                    "name": "next-task-waits",
                    "arms": {
                        "with": [
                            _run(True, a, {"picks": True, "guard": True}),
                            _run(False, b, {"picks": False, "guard": True}),
                        ]
                    },
                }
            ]
        }

        stats = bench.summarise(result)

        case = stats["next-task-waits"]
        assert (case.runs, case.errored, case.pass_rate) == (2, 0, 0.5)
        assert case.grader_pass_rates == {"picks": 0.5, "guard": 1.0}
        assert (case.cost_usd.mean, case.cost_usd.stdev) == pytest.approx((0.2, 0.1))
        assert case.turns == bench.Stat(3, 1)

    def test_errored_run_counts_as_fail_without_tokens(
        self, tmp_path: pathlib.Path
    ) -> None:
        a = _trace(tmp_path, "a", _result_line(cost=0.1))
        result = {
            "cases": [
                {
                    "name": "x",
                    "arms": {
                        "with": [_run(True, a, {"g": True}), _run(False, None, {})]
                    },
                }
            ]
        }

        case = bench.summarise(result)["x"]

        assert (case.runs, case.errored, case.pass_rate) == (2, 1, 0.5)
        assert case.cost_usd == bench.Stat(0.1, 0)
        assert case.grader_pass_rates == {"g": 1.0}


class TestCaseStats:
    def test_json_round_trip(self) -> None:
        stats = bench.CaseStats(
            runs=2,
            errored=0,
            pass_rate=0.5,
            grader_pass_rates={"g": 0.5},
            cost_usd=bench.Stat(0.2, 0.1),
            input_tokens=bench.Stat(80000, 10),
            output_tokens=bench.Stat(1000, 5),
            turns=bench.Stat(3, 1),
        )

        restored = bench.CaseStats.from_json(json.loads(json.dumps(stats.to_json())))

        assert restored == stats


def _stats(cost: float = 0.2) -> bench.CaseStats:
    return bench.CaseStats(
        runs=5,
        errored=0,
        pass_rate=1.0,
        grader_pass_rates={"g": 1.0},
        cost_usd=bench.Stat(cost, 0.01),
        input_tokens=bench.Stat(80000, 100),
        output_tokens=bench.Stat(1000, 10),
        turns=bench.Stat(4, 1),
    )


def _tag_result(
    dirty: bool = False,
    claude_version: str = "2.1.329",
    model: str = "claude-opus-5-5",
) -> bench.TagResult:
    return bench.TagResult(
        tag="next-task",
        commit="abc123",
        dirty=dirty,
        claude_version=claude_version,
        model=model,
        runs=5,
        date="2026-11-26",
        cases={"next-task-waits": _stats()},
    )


class TestCaseTags:
    def test_happy_path(self) -> None:
        tags = bench.case_tags("name: x\ntags: [next-task, guard]\n")

        assert tags == ["next-task", "guard"]

    def test_no_tags(self) -> None:
        tags = bench.case_tags("name: x\n")

        assert tags == []

    def test_raises_for_block_list(self) -> None:
        with pytest.raises(ValueError, match=r"tags: \[a, b\]"):
            bench.case_tags("name: x\ntags:\n  - a\n")


class TestCasesForTags:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        for name, tags in [("b", "[plan]"), ("a", "[next-task, plan]"), ("c", "[cli]")]:
            (tmp_path / name).mkdir()
            (tmp_path / name / "case.yaml").write_text(f"name: {name}\ntags: {tags}\n")
        (tmp_path / "results").mkdir()

        cases = bench.cases_for_tags(tmp_path, ["plan"])

        assert cases == ["a", "b"]


class TestTagResult:
    def test_round_trip(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "next-task.json"
        result = _tag_result()

        result.save(path)

        assert bench.TagResult.load(path) == result
        assert path.read_text().endswith("}\n")

    def test_load_missing_is_none(self, tmp_path: pathlib.Path) -> None:
        loaded = bench.TagResult.load(tmp_path / "missing.json")

        assert loaded is None


class TestBaselineValid:
    @pytest.mark.parametrize(
        ("result", "changed", "expected"),
        [
            pytest.param(_tag_result(), [], True, id="valid"),
            pytest.param(
                _tag_result(), ["src/saikei/web.py"], True, id="ui_only_change"
            ),
            pytest.param(
                _tag_result(), ["src/saikei/static/page.js"], True, id="static_change"
            ),
            pytest.param(_tag_result(), ["src/saikei/cli.py"], False, id="cli_change"),
            pytest.param(_tag_result(), ["evals/x/case.yaml"], False, id="case_change"),
            pytest.param(
                _tag_result(claude_version="2.1.400"),
                [],
                False,
                id="other_claude_version",
            ),
            pytest.param(
                _tag_result(model="claude-sonnet-5-5"), [], False, id="other_model"
            ),
        ],
    )
    def test_happy_path(
        self, result: bench.TagResult, changed: list[str], expected: bool
    ) -> None:
        valid = bench.baseline_valid(result, "2.1.329", "claude-opus-5-5", changed)

        assert valid is expected

    def test_dirty_commit_is_never_valid(self) -> None:
        valid = bench.baseline_valid(
            _tag_result(dirty=True), "2.1.329", "claude-opus-5-5", []
        )

        assert valid is False


class TestEstimateUsd:
    def test_happy_path(self) -> None:
        estimate = bench.estimate_usd(
            ["stored", "new"], {"stored": _stats(cost=0.2)}, runs=5, arms=2
        )

        assert estimate == pytest.approx((0.2 + 0.3) * 5 * 2)  # pyright: ignore[reportUnknownMemberType] -- pytest.approx is untyped


class TestSummariseMissingTrace:
    def test_missing_trace_counts_as_errored(self, tmp_path: pathlib.Path) -> None:
        result = {
            "cases": [
                {
                    "name": "x",
                    "arms": {
                        "with": [_run(True, tmp_path / "gone.jsonl", {"g": True})]
                    },
                }
            ]
        }

        case = bench.summarise(result)["x"]

        assert case.errored == 1


class TestAssembleSuite:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        plugin = tmp_path / "plugin"
        (plugin / "skills" / "next-task").mkdir(parents=True)
        (plugin / "skills" / "next-task" / "SKILL.md").write_text("skill")
        evals = tmp_path / "evals"
        (evals / "case-a").mkdir(parents=True)
        (evals / "case-a" / "case.yaml").write_text("name: case-a\n")
        (evals / "results").mkdir()
        (evals / "results" / "next-task.json").write_text("{}")
        (evals / "traces" / "run").mkdir(parents=True)
        (evals / "setup.sh").write_text('uv pip install "$EVAL_BONSAI_WHEEL"\n')

        suite = bench.assemble_suite(
            plugin, evals, tmp_path / "dest", {"EVAL_BONSAI_WHEEL": "/w/s it.whl"}
        )

        assert (suite / "skills" / "next-task" / "SKILL.md").read_text() == "skill"
        assert (suite / "evals" / "case-a" / "case.yaml").exists()
        assert not (suite / "evals" / "results").exists()
        assert not (suite / "evals" / "traces").exists()
        assert (suite / "evals" / "setup.sh").read_text() == (
            "export EVAL_BONSAI_WHEEL='/w/s it.whl'\n"
            'uv pip install "$EVAL_BONSAI_WHEEL"\n'
        )


class TestComparisonTable:
    def test_happy_path(self) -> None:
        baseline = {"c": _stats(cost=0.2)}
        overlapping = {"c": _stats(cost=0.21)}
        separated = {"c": _stats(cost=0.5)}

        close = bench.comparison_table(baseline, overlapping)
        far = bench.comparison_table(baseline, separated)

        assert "cost" in close
        assert "within noise" in close.split("cost")[1].splitlines()[0]
        assert "within noise" not in far.split("cost")[1].splitlines()[0]

    def test_without_baseline(self) -> None:
        table = bench.comparison_table(None, {"c": _stats()})

        assert "c" in table
        assert "within noise" not in table


class _FakeSubprocess:
    """Stands in for ``subprocess.run``: records argv and plays git, uv and claude."""

    def __init__(
        self, root: pathlib.Path, *, partial: bool = False, fail_build: bool = False
    ) -> None:
        self.root = root
        self.partial = partial
        self.fail_build = fail_build
        self.calls: list[list[str]] = []

    def __call__(
        self, argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        if argv[:2] == ["caffeinate", "-i"]:
            argv = argv[2:]
        out = ""
        if argv[:2] == ["git", "rev-parse"]:
            out = str(self.root) if "--show-toplevel" in argv else "abc123"
        elif argv[:2] == ["git", "worktree"] and argv[2] == "add":
            checkout = pathlib.Path(argv[-2])
            (checkout / "src" / "saikei" / "claude_plugin").mkdir(parents=True)
        elif argv[:2] == ["uv", "build"]:
            if self.fail_build and kwargs.get("cwd") != self.root:
                raise subprocess.CalledProcessError(1, argv)
            out_dir = pathlib.Path(argv[argv.index("--out-dir") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "saikei-0.0.0-py3-none-any.whl").write_text("")
        elif argv[:1] == ["claude"] and "eval" in argv:
            json_path = pathlib.Path(argv[argv.index("--json") + 1])
            cases: list[dict[str, object]] = []
            if argv[argv.index("--ablation") + 1] == "with-without":
                no_run = _run(False, None, {})
                arms = {"with": [no_run], "without": [no_run]}
                cases = [{"name": "case-a", "arms": arms}]
            json_path.write_text(
                json.dumps(
                    {
                        "claudeVersion": "2.1.329",
                        "costUsd": 0.1,
                        "partial": self.partial,
                        "cases": cases,
                    }
                )
            )
        err = (
            "⚠ kept /private/tmp/e-x: …\nReport: /tmp/report.html\nWrote /tmp/r.json\n"
            "✗ evals/bad/case.yaml: invalid case.yaml\n"
        )
        return subprocess.CompletedProcess(argv, 0, out, err if "eval" in argv else "")


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    root = tmp_path / "repo"
    (root / "src" / "saikei" / "claude_plugin").mkdir(parents=True)
    (root / "evals" / "case-a").mkdir(parents=True)
    (root / "evals" / "case-a" / "case.yaml").write_text("name: case-a\ntags: [x]\n")
    (root / "evals" / "setup.sh").write_text("")
    return root


class TestRun:
    def test_partial_result_is_not_stored(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _repo(tmp_path)
        fake = _FakeSubprocess(root, partial=True)
        monkeypatch.setattr(bench.subprocess, "run", fake)

        result = click.testing.CliRunner().invoke(
            bench.main, ["run", "--tag", "x", "--max-cost-usd", "1"]
        )

        assert result.exit_code == 0, result.output
        assert any("eval" in argv for argv in fake.calls)
        assert not (root / "evals" / "results").exists()

    def test_worktree_removed_on_failure(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _repo(tmp_path)
        fake = _FakeSubprocess(root, fail_build=True)
        monkeypatch.setattr(bench.subprocess, "run", fake)

        click.testing.CliRunner().invoke(
            bench.main,
            ["run", "--tag", "x", "--max-cost-usd", "1", "--baseline", "main"],
        )

        assert any(argv[:3] == ["git", "worktree", "remove"] for argv in fake.calls)

    def test_traces_folder_per_arm(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _repo(tmp_path)
        monkeypatch.setattr(bench.subprocess, "run", _FakeSubprocess(root))

        result = click.testing.CliRunner().invoke(
            bench.main,
            ["run", "--tag", "x", "--max-cost-usd", "1", "--baseline", "main"],
        )

        assert result.exit_code == 0, result.output
        [current] = (root / "evals" / "traces").glob("*/working-tree/result.json")
        assert len(list((root / "evals" / "traces").glob("*/main/result.json"))) == 1
        assert f"traces: {current.parent.parent.relative_to(root)}" in result.output

    def test_trace_copy_failure_keeps_results(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _repo(tmp_path)
        monkeypatch.setattr(bench.subprocess, "run", _FakeSubprocess(root))

        def broken_keep_traces(*args: object) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(bench, "keep_traces", broken_keep_traces)

        result = click.testing.CliRunner().invoke(
            bench.main, ["run", "--tag", "x", "--max-cost-usd", "1"]
        )

        assert result.exit_code == 0, result.output
        assert "traces not kept: disk full" in result.output
        assert (root / "evals" / "results" / "x.json").exists()

    def test_requires_max_cost(self) -> None:
        result = click.testing.CliRunner().invoke(bench.main, ["run", "--tag", "x"])

        assert result.exit_code != 0
        assert "--max-cost-usd" in result.output


class TestCaffeinate:
    def _eval_argv(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, which: str | None
    ) -> list[str]:
        root = _repo(tmp_path)
        fake = _FakeSubprocess(root)
        monkeypatch.setattr(bench.subprocess, "run", fake)

        def fake_which(name: str) -> str | None:
            return which if name == "caffeinate" else None

        monkeypatch.setattr(bench.shutil, "which", fake_which)

        result = click.testing.CliRunner().invoke(
            bench.main, ["run", "--tag", "x", "--max-cost-usd", "1"]
        )

        assert result.exit_code == 0, result.output
        [argv] = [argv for argv in fake.calls if "eval" in argv]
        return argv

    def test_prefix_when_available(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        argv = self._eval_argv(tmp_path, monkeypatch, "/usr/bin/caffeinate")

        assert argv[:5] == ["caffeinate", "-i", "claude", "plugin", "eval"]

    def test_no_prefix_without_caffeinate(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        argv = self._eval_argv(tmp_path, monkeypatch, None)

        assert argv[:3] == ["claude", "plugin", "eval"]


class TestKeepTraces:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        first = tmp_path / "a.jsonl"
        first.write_text("a")
        second = tmp_path / "b.jsonl"
        second.write_text("b")
        runs = [_run(True, first, {}), _run(True, second, {}), _run(False, None, {})]
        result = {"cases": [{"name": "x", "arms": {"with": runs}}]}
        dest = tmp_path / "traces" / "working-tree"

        bench.keep_traces(result, dest)

        assert (dest / "x-1.jsonl").read_text() == "a"
        assert (dest / "x-2.jsonl").read_text() == "b"
        assert not (dest / "x-3.jsonl").exists()
        assert json.loads((dest / "result.json").read_text()) == result

    def test_missing_trace_file_is_skipped(self, tmp_path: pathlib.Path) -> None:
        gone = tmp_path / "gone.jsonl"
        result = {"cases": [{"name": "x", "arms": {"with": [_run(True, gone, {})]}}]}
        dest = tmp_path / "traces"

        bench.keep_traces(result, dest)

        assert not (dest / "x-1.jsonl").exists()
        assert (dest / "result.json").exists()


class TestRemoveKeptDirs:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        kept = tmp_path / "e-abc"
        trace = _trace(tmp_path, "t", _result_line())
        (kept / "out").mkdir(parents=True)
        trace = trace.rename(kept / "out" / "trace.jsonl")
        (kept / "sealed").mkdir()
        (kept / "sealed" / "f").write_text("x")
        (kept / "sealed").chmod(0)
        kept.chmod(0o500)
        result = {"cases": [{"name": "x", "arms": {"with": [_run(True, trace, {})]}}]}

        bench.remove_kept_dirs(result)

        assert not kept.exists()


class TestRunShowsEvalProblems:
    def test_load_errors_are_shown(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _repo(tmp_path)
        monkeypatch.setattr(bench.subprocess, "run", _FakeSubprocess(root))

        result = click.testing.CliRunner().invoke(
            bench.main, ["run", "--tag", "x", "--max-cost-usd", "1"]
        )

        assert "✗ evals/bad/case.yaml: invalid case.yaml" in result.output
        assert "⚠ kept" not in result.output
        assert "Report:" not in result.output
        assert "Wrote" not in result.output


class TestFailedVerdicts:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        run = {
            "tracePath": str(_trace(tmp_path, "t", _result_line())),
            "graders": [
                {"name": "ok", "passed": True},
                {
                    "name": "plan",
                    "passed": False,
                    "explanation": "judge votes: FAIL",
                    "evidence": "I made the change.",
                },
            ],
        }
        result = {"cases": [{"name": "c", "arms": {"with": [run]}}]}

        verdicts = bench.failed_verdicts(result)

        assert verdicts == ["c run 1 plan: judge votes: FAIL | I made the change."]


class TestErroredRunsFail:
    def test_passed_run_without_usage_counts_as_failed(
        self, tmp_path: pathlib.Path
    ) -> None:
        trace = _trace(tmp_path, "t", {"type": "system"})
        result = {
            "cases": [{"name": "x", "arms": {"with": [_run(True, trace, {"g": True})]}}]
        }

        case = bench.summarise(result)["x"]

        assert (case.errored, case.pass_rate) == (1, 0.0)

    def test_errored_run_is_listed(self, tmp_path: pathlib.Path) -> None:
        run = _run(True, tmp_path / "gone.jsonl", {"g": True}) | {"error": "timed out"}
        result = {"cases": [{"name": "x", "arms": {"with": [run]}}]}

        verdicts = bench.failed_verdicts(result)

        assert verdicts == ["x run 1 errored: timed out"]


class TestReviewFixes:
    def test_failed_baseline_keeps_current_results(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _repo(tmp_path)
        monkeypatch.setattr(
            bench.subprocess, "run", _FakeSubprocess(root, fail_build=True)
        )

        result = click.testing.CliRunner().invoke(
            bench.main,
            ["run", "--tag", "x", "--max-cost-usd", "1", "--baseline", "main"],
        )

        assert result.exit_code == 0, result.output
        assert "baseline failed" in result.output
        assert (root / "evals" / "results" / "x.json").exists()

    def test_no_baseline_after_partial_current_arm(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _repo(tmp_path)
        fake = _FakeSubprocess(root, partial=True)
        monkeypatch.setattr(bench.subprocess, "run", fake)

        result = click.testing.CliRunner().invoke(
            bench.main,
            ["run", "--tag", "x", "--max-cost-usd", "1", "--baseline", "main"],
        )

        assert "baseline skipped" in result.output
        assert not any(argv[:3] == ["git", "worktree", "add"] for argv in fake.calls)

    def test_commit_and_dirty_read_before_the_run(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _repo(tmp_path)
        fake = _FakeSubprocess(root)
        monkeypatch.setattr(bench.subprocess, "run", fake)

        click.testing.CliRunner().invoke(
            bench.main, ["run", "--tag", "x", "--max-cost-usd", "1"]
        )

        commands = [" ".join(argv[:3]) for argv in fake.calls]
        eval_at = next(i for i, argv in enumerate(fake.calls) if "eval" in argv)
        assert commands.index("git rev-parse HEAD") < eval_at
        status = next(argv for argv in fake.calls if argv[:2] == ["git", "status"])
        assert fake.calls.index(status) < eval_at
        assert ":!evals/results" in status


class TestRemoveKeptDirsSafety:
    def test_skips_unexpected_layout(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "x").mkdir()
        trace = _trace(tmp_path / "x", "trace", _result_line())
        result = {"cases": [{"name": "x", "arms": {"with": [_run(True, trace, {})]}}]}

        bench.remove_kept_dirs(result)

        assert trace.exists()


class TestTimedOutAfterResult:
    """A background task (e.g. ``bonsai await``) keeps headless claude alive after the
    agent's turn ended; the eval then reports a timeout although the run finished."""

    def _result(
        self, trace: pathlib.Path, graders: dict[str, bool]
    ) -> dict[str, object]:
        run = _run(False, trace, graders) | {"error": "timed out after 90s"}
        return {"cases": [{"name": "x", "arms": {"with": [run]}}]}

    def test_counts_as_completed(self, tmp_path: pathlib.Path) -> None:
        trace = _trace(tmp_path, "t", _result_line(cost=0.18))

        case = bench.summarise(self._result(trace, {"g": True, "h": True}))["x"]

        assert (case.errored, case.pass_rate) == (0, 1.0)
        assert case.cost_usd == bench.Stat(0.18, 0)

    def test_fails_when_a_grader_fails(self, tmp_path: pathlib.Path) -> None:
        trace = _trace(tmp_path, "t", _result_line())

        case = bench.summarise(self._result(trace, {"g": True, "h": False}))["x"]

        assert (case.errored, case.pass_rate) == (0, 0.0)

    def test_not_listed_as_errored(self, tmp_path: pathlib.Path) -> None:
        trace = _trace(tmp_path, "t", _result_line())

        verdicts = bench.failed_verdicts(self._result(trace, {"g": True}))

        assert verdicts == []

    def test_other_errors_still_count(self, tmp_path: pathlib.Path) -> None:
        trace = _trace(tmp_path, "t", _result_line())
        result = self._result(trace, {"g": True})
        run = _mapping_run(result)
        run["error"] = "exit 1: spend limit"

        case = bench.summarise(result)["x"]

        assert case.errored == 1


def _mapping_run(result: dict[str, object]) -> dict[str, object]:
    cases = result["cases"]
    assert isinstance(cases, list)
    return cases[0]["arms"]["with"][0]  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType] -- test fixture built above


class TestControl:
    def test_summarise_without_arm(self, tmp_path: pathlib.Path) -> None:
        a = _trace(tmp_path, "a", _result_line(cost=0.1))
        b = _trace(tmp_path, "b", _result_line(cost=0.3))
        result = {
            "cases": [
                {
                    "name": "x",
                    "arms": {
                        "with": [_run(True, a, {"g": True})],
                        "without": [_run(False, b, {"g": False})],
                    },
                }
            ]
        }

        control = bench.summarise(result, "without")["x"]

        assert (control.pass_rate, control.cost_usd) == (0.0, bench.Stat(0.3, 0))

    def test_summarise_missing_arm_is_empty(self, tmp_path: pathlib.Path) -> None:
        a = _trace(tmp_path, "a", _result_line())
        result = {"cases": [{"name": "x", "arms": {"with": [_run(True, a, {})]}}]}

        assert bench.summarise(result, "without") == {}

    def test_tag_result_round_trip_with_control(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "r.json"
        result = dataclasses.replace(
            _tag_result(), control={"next-task-waits": _stats(cost=0.5)}
        )

        result.save(path)

        assert bench.TagResult.load(path) == result

    def test_load_without_control(self, tmp_path: pathlib.Path) -> None:
        path = tmp_path / "r.json"
        _tag_result().save(path)
        data = json.loads(path.read_text())
        del data["control"]
        path.write_text(json.dumps(data))

        loaded = bench.TagResult.load(path)

        assert loaded is not None and loaded.control == {}

    def test_comparison_table_control_column(self) -> None:
        control = {"c": dataclasses.replace(_stats(), pass_rate=0.25)}

        table = bench.comparison_table(None, {"c": _stats()}, control)

        assert "control" in table.splitlines()[0]
        assert "0.25" in table.split("pass rate")[1].splitlines()[0]

    def test_run_control_flag(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _repo(tmp_path)
        fake = _FakeSubprocess(root)
        monkeypatch.setattr(bench.subprocess, "run", fake)

        result = click.testing.CliRunner().invoke(
            bench.main,
            ["run", "--tag", "x", "--max-cost-usd", "1", "--baseline", "main",
             "--control"],
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        ablations = [
            argv[argv.index("--ablation") + 1] for argv in fake.calls if "eval" in argv
        ]
        assert ablations == ["with-without", "none"]
        stored = json.loads((root / "evals" / "results" / "x.json").read_text())
        assert set(stored["control"]) == {"case-a"}
        assert "control" in result.output

    def test_keep_traces_control_prefix(self, tmp_path: pathlib.Path) -> None:
        with_trace = tmp_path / "a.jsonl"
        with_trace.write_text("with")
        without_trace = tmp_path / "b.jsonl"
        without_trace.write_text("without")
        result = {
            "cases": [
                {
                    "name": "x",
                    "arms": {
                        "with": [_run(True, with_trace, {})],
                        "without": [_run(True, without_trace, {})],
                    },
                }
            ]
        }
        dest = tmp_path / "traces"

        bench.keep_traces(result, dest)

        assert (dest / "x-1.jsonl").read_text() == "with"
        assert (dest / "control-x-1.jsonl").read_text() == "without"

    def test_remove_kept_dirs_without_arm(self, tmp_path: pathlib.Path) -> None:
        kept = tmp_path / "e-ctl"
        (kept / "out").mkdir(parents=True)
        trace = _trace(kept / "out", "trace", _result_line())
        result = {
            "cases": [
                {"name": "x", "arms": {"with": [], "without": [_run(True, trace, {})]}}
            ]
        }

        bench.remove_kept_dirs(result)

        assert not kept.exists()

    def test_estimate_control_counts_arm(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = _repo(tmp_path)
        monkeypatch.setattr(bench.subprocess, "run", _FakeSubprocess(root))

        result = click.testing.CliRunner().invoke(
            bench.main, ["estimate", "--tag", "x", "--runs", "1", "--control"]
        )

        assert result.exit_code == 0, result.output
        assert "× 2 arms" in result.output
