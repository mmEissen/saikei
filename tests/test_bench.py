import json
import pathlib

import bench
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
