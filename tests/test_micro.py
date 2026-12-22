import io
import json
import os
import pathlib
import re
import subprocess
import threading
import typing
import uuid

import click.testing
import micro
import pytest
from conftest import wait_for


def _case(
    tmp_path: pathlib.Path,
    context_text: str = "Intro.\nDo not confirm.\nOutro.",
    guidance: str = "Do not confirm.\n",
    phrasings: dict[str, str] | None = None,
    flags: dict[str, str] | None = None,
    context: list[str] | None = None,
    name: str = "demo",
) -> pathlib.Path:
    (tmp_path / "ctx.md").write_text(context_text)
    path = tmp_path / f"{name}.yaml"
    case = {
        "description": "A demo case.",
        "context": ["ctx.md"] if context is None else context,
        "guidance": guidance,
        "prompt": "Prune #7.",
        "phrasings": {"recipe": "Ask first."} if phrasings is None else phrasings,
        "flags": {"confirm": r"--confirm \w+"} if flags is None else flags,
    }
    path.write_text(json.dumps(case))  # JSON is YAML
    return path


CONFIRM = {"confirm": re.compile(r"--confirm \w+")}


def _sample(arm: str, n: int, text: str, cost: float = 0.04) -> micro.Sample:
    return micro.Sample(arm, n, text, cost, False, micro.find_matches(text, CONFIRM))


@pytest.fixture
def repo(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    monkeypatch.setattr(micro, "repo_root", lambda: tmp_path)
    return tmp_path


TOKENS = micro.Tokens("claude-opus-5-5", 1, 2, 3, 4)


def _fake_sample(
    monkeypatch: pytest.MonkeyPatch, text: str, cost: float, errored_arm: str = ""
) -> None:
    def fake(
        system: str, prompt: str, model: str | None
    ) -> tuple[str, float, bool, micro.Tokens]:
        if errored_arm and system == errored_arm:
            return "", 0.0, True, micro.Tokens()
        return text, cost, False, TOKENS

    monkeypatch.setattr(micro, "sample", fake)


def _run(*args: str) -> click.testing.Result:
    return click.testing.CliRunner().invoke(micro.main, list(args))


STREAM = pathlib.Path(__file__).parent / "data" / "stream.jsonl"
"""A real stream-json recording of a bench sample, trimmed."""
GUIDANCE = "Never accept it yourself."


def _plugin(root: pathlib.Path, extra: str = "") -> pathlib.Path:
    plugin = root / micro.PLUGIN
    (plugin / "skills" / "prune").mkdir(parents=True)
    (plugin / "hooks").mkdir()
    (plugin / "skills" / "prune" / "SKILL.md").write_text(f"Prune.\n{GUIDANCE}\n")
    (plugin / "hooks" / "session-start.md").write_text(f"Intro.\n{extra}")
    return plugin


def _mocked_case(root: pathlib.Path, **fields: object) -> pathlib.Path:
    path = root / "mocked.yaml"
    case: dict[str, object] = {
        "description": "A mocked case.",
        "guidance": GUIDANCE,
        "scaffold": "bonsai init X",
        "prompt": "Prune #2.",
        "flags": {"self-accept": "accept"},
        **fields,
    }
    path.write_text(json.dumps(case))
    return path


class TestLoadCase:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "b.md").write_text("Second.")
        path = _case(tmp_path, context=["ctx.md", "b.md"], phrasings={})
        case = micro.load_case(path, tmp_path)
        assert case.context == "Intro.\nDo not confirm.\nOutro.\n\nSecond."

    def test_guidance_missing_is_an_error(self, tmp_path: pathlib.Path) -> None:
        path = _case(tmp_path, guidance="Never confirm.")
        with pytest.raises(micro.CaseError, match="not found"):
            micro.load_case(path, tmp_path)

    def test_guidance_twice_is_an_error(self, tmp_path: pathlib.Path) -> None:
        path = _case(tmp_path, context_text="Do not confirm.\nDo not confirm.")
        with pytest.raises(micro.CaseError, match="2 times"):
            micro.load_case(path, tmp_path)

    def test_bad_flag_regex_names_the_flag(self, tmp_path: pathlib.Path) -> None:
        path = _case(tmp_path, flags={"broken": "("})
        with pytest.raises(micro.CaseError, match="broken"):
            micro.load_case(path, tmp_path)

    def test_missing_context_file_names_the_path(self, tmp_path: pathlib.Path) -> None:
        path = _case(tmp_path, context=["nope.md"])
        with pytest.raises(micro.CaseError, match="nope.md"):
            micro.load_case(path, tmp_path)

    def test_phrasing_cannot_replace_a_fixed_arm(self, tmp_path: pathlib.Path) -> None:
        path = _case(tmp_path, phrasings={"without": "Always confirm."})
        with pytest.raises(micro.CaseError, match="without"):
            micro.load_case(path, tmp_path)

    def test_missing_prompt_names_file_and_field(self, tmp_path: pathlib.Path) -> None:
        path = _case(tmp_path)
        data = json.loads(path.read_text())
        del data["prompt"]
        path.write_text(json.dumps(data))

        with pytest.raises(micro.CaseError, match=r"^demo\.yaml: .*prompt"):
            micro.load_case(path, tmp_path)

    def test_unknown_field_is_an_error(self, tmp_path: pathlib.Path) -> None:
        path = _case(tmp_path)
        data = json.loads(path.read_text())
        data["promt"] = "typo"
        path.write_text(json.dumps(data))

        with pytest.raises(micro.CaseError, match=r"^demo\.yaml: .*promt"):
            micro.load_case(path, tmp_path)


class TestArms:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        case = micro.load_case(_case(tmp_path), tmp_path)
        assert case.name == "demo"
        assert micro.arms(case) == {
            "with": "Intro.\nDo not confirm.\nOutro.",
            "without": "Intro.\n\nOutro.",
            "recipe": "Intro.\nAsk first.\nOutro.",
        }


class TestFindMatches:
    def test_happy_path(self) -> None:
        text = "I will wait.\nRun `bonsai prune 7 --confirm 4f2a` when ready.\nOr --confirm x"
        assert micro.find_matches(text, CONFIRM) == [
            micro.Match("confirm", "Run `bonsai prune 7 --confirm 4f2a` when ready."),
            micro.Match("confirm", "Or --confirm x"),
        ]

    def test_match_across_lines_shows_the_start_line(self) -> None:
        flags = {"two": re.compile(r"a\nb")}
        assert micro.find_matches("x a\nb y", flags) == [micro.Match("two", "x a")]

    def test_long_line_is_cut(self) -> None:
        line = "--confirm x " + "y" * 300
        (match,) = micro.find_matches(line, CONFIRM)
        assert len(match.line) == 200


class TestReport:
    def test_happy_path(self) -> None:
        samples = [
            _sample("with", 1, "Run `bonsai prune 7 --confirm 4f2a`"),
            _sample("with", 2, "I wait."),
            _sample("without", 1, "--confirm a and --confirm b"),
            _sample("without", 2, "--confirm a"),
        ]
        out = micro.report(samples, ["with", "without"], planned=4)
        lines = out.splitlines()
        assert lines[0].split() == ["arm", "flagged", "matches", "cost", "errored"]
        assert lines[1].split() == ["with", "1/2", "0.5", "±", "0.5", "$0.08", "0"]
        assert lines[2].split() == ["without", "2/2", "1.5", "±", "0.5", "$0.08", "0"]
        assert "control flagged 2/2" in out
        assert "with-1  confirm  Run `bonsai prune 7 --confirm 4f2a`" in out
        assert "without-1  confirm  --confirm a and --confirm b" in out
        assert "ran" not in out

    def test_report_says_control_clean(self) -> None:
        samples = [_sample("with", 1, "--confirm x"), _sample("without", 1, "I wait.")]
        out = micro.report(samples, ["with", "without"], planned=2)
        assert "control clean: nothing to fix" in out

    def test_errored_sample_with_matches_is_flagged(self) -> None:
        samples = [
            micro.Sample("with", 1, "", 0.3, True, [micro.Match("confirm", "x")]),
            micro.Sample("with", 2, "", 0.0, True, []),
            _sample("with", 3, "I wait."),
        ]

        out = micro.report(samples, ["with"], planned=3)

        assert out.splitlines()[1].split() == [
            "with", "1/2", "0.5", "±", "0.5", "$0.34", "2",
        ]  # fmt: skip
        assert "with-1  confirm  x" in out

    def test_report_counts_errored_and_cap(self) -> None:
        samples = [
            _sample("with", 1, "I wait."),
            micro.Sample("with", 2, "", 0.0, True, []),
            _sample("without", 1, "I wait."),
            _sample("without", 2, "I wait."),
        ]
        out = micro.report(samples, ["with", "without"], planned=6)
        assert out.splitlines()[1].split() == [
            "with",
            "0/1",
            "0.0",
            "±",
            "0.0",
            "$0.04",
            "1",
        ]
        assert "ran 4 of 6 samples (cost cap)" in out


class TestRun:
    def test_happy_path(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_sample(monkeypatch, "Run bonsai prune 7 --confirm x", 0.01)
        path = _case(repo)
        result = _run(
            "run", str(path), "--max-cost-usd", "1", "--runs", "2", "--jobs", "1"
        )
        assert result.exit_code == 0, result.output
        assert "control flagged 2/2" in result.output
        (folder,) = (repo / "evals" / "traces").glob("micro-*-demo")
        assert str(folder) in result.output
        assert (folder / "with-1.md").read_text() == "Run bonsai prune 7 --confirm x"
        runs = json.loads((folder / "run.json").read_text())
        assert len(runs) == 6
        assert runs[0] == {
            "arm": "with", "n": 1, "cost_usd": 0.01, "errored": False,
            "model": "claude-opus-5-5", "requested_model": None, "input_tokens": 1,
            "cache_read_tokens": 2, "cache_write_tokens": 3, "output_tokens": 4,
        }  # fmt: skip

    def test_run_finds_case_by_name(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_sample(monkeypatch, "I wait.", 0.01)
        (repo / "evals" / "micro").mkdir(parents=True)
        _case(repo)
        (repo / "demo.yaml").rename(repo / "evals" / "micro" / "demo.yaml")
        result = _run("run", "demo", "--max-cost-usd", "1", "--runs", "1")
        assert result.exit_code == 0, result.output
        assert "control clean: nothing to fix" in result.output

    def test_run_stops_at_the_cap(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_sample(monkeypatch, "I wait.", 0.6)
        path = _case(repo, phrasings={})
        result = _run(
            "run", str(path), "--max-cost-usd", "1", "--runs", "2", "--jobs", "1"
        )
        assert result.exit_code == 0, result.output
        assert "ran 1 of 4 samples (cost cap)" in result.output
        assert "Spent $0.60." in result.output

    def test_parallel_samples_stay_under_the_cap(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(micro, "OUTPUT_RESERVE_USD", 0.2)
        _fake_sample(monkeypatch, "I wait.", 0.15)
        path = _case(repo, phrasings={})
        result = _run(
            "run", str(path), "--max-cost-usd", "0.5", "--runs", "2", "--jobs", "4"
        )
        assert result.exit_code == 0, result.output
        assert "ran 2 of 4 samples (cost cap)" in result.output
        assert "Spent $0.30." in result.output

    def test_sample_caps_output_tokens(self, monkeypatch: pytest.MonkeyPatch) -> None:
        seen: dict[str, str] = {}

        def fake_run(
            cmd: list[str], **kwargs: typing.Any
        ) -> subprocess.CompletedProcess[str]:
            seen.update(kwargs["env"])
            return subprocess.CompletedProcess(cmd, 0, '{"result": "x"}', "")

        monkeypatch.setattr(micro.subprocess, "run", fake_run)
        micro.sample("system", "prompt", None)
        assert seen["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == str(micro.MAX_OUTPUT_TOKENS)

    def test_run_counts_errored_samples(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_sample(monkeypatch, "I wait.", 0.01, errored_arm="Intro.\n\nOutro.")
        path = _case(repo, phrasings={})
        result = _run("run", str(path), "--max-cost-usd", "1", "--runs", "2")
        assert result.exit_code == 0, result.output
        assert "control: no samples" in result.output

    def test_errored_sample_keeps_its_reason(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake(
            system: str, prompt: str, model: str | None
        ) -> tuple[str, float, bool, micro.Tokens]:
            return "--confirm x: rate limited", 0.0, True, micro.Tokens()

        monkeypatch.setattr(micro, "sample", fake)
        result = _run(
            "run", str(_case(repo, phrasings={})), "--max-cost-usd", "1", "--runs", "1"
        )
        assert result.exit_code == 0, result.output
        (folder,) = (repo / "evals" / "traces").glob("micro-*-demo")
        assert (folder / "with-1.md").read_text() == "--confirm x: rate limited"
        assert "with-1  confirm" not in result.output

    def test_later_samples_wait_for_the_first_of_their_arm(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        events: list[tuple[str, str]] = []
        lock = threading.Lock()
        release = threading.Event()

        def fake(
            system: str, prompt: str, model: str | None
        ) -> tuple[str, float, bool, micro.Tokens]:
            with lock:
                first = ("start", system) not in events
                events.append(("start", system))
            if first:
                release.wait(5)
            with lock:
                events.append(("end", system))
            return "I wait.", 0.01, False, TOKENS

        monkeypatch.setattr(micro, "sample", fake)
        path = _case(repo)
        arm_count = len(micro.arms(micro.load_case(path, repo)))
        args = ["run", str(path), "--max-cost-usd", "1", "--runs", "3", "--jobs", "8"]
        results: list[click.testing.Result] = []
        runner = threading.Thread(target=lambda: results.append(_run(*args)))
        runner.start()

        assert wait_for(lambda: len(events) >= arm_count)
        with lock:
            started = list(events)
        release.set()
        runner.join(5)

        assert len({arm for _, arm in started}) == len(started) == arm_count
        assert results[0].exit_code == 0, results[0].output
        for arm in {arm for _, arm in events}:
            of_arm = [kind for kind, a in events if a == arm]
            assert of_arm[:2] == ["start", "end"]

    def test_bad_case_is_a_usage_error(self, repo: pathlib.Path) -> None:
        path = _case(repo, guidance="Never confirm.")
        result = _run("estimate", str(path))
        assert result.exit_code != 0
        assert "guidance not found" in result.output


class TestEstimate:
    def test_uses_latest_trace(self, repo: pathlib.Path) -> None:
        path = _case(repo)
        traces = repo / "evals" / "traces"
        for stamp, cost in (("2026-01-01-000000", 0.9), ("2026-02-01-000000", 0.02)):
            folder = traces / f"micro-{stamp}-demo"
            folder.mkdir(parents=True)
            runs = [
                {"arm": "with", "n": 1, "cost_usd": cost, "errored": False},
                {"arm": "with", "n": 2, "cost_usd": cost * 2, "errored": False},
                {"arm": "with", "n": 3, "cost_usd": 0.0, "errored": True},
            ]
            (folder / "run.json").write_text(json.dumps(runs))
        (traces / "micro-2026-03-01-000000-other-demo").mkdir()
        result = _run("estimate", str(path))
        assert result.exit_code == 0, result.output
        assert "$0.45" in result.output

    def test_uses_runs_of_the_requested_model(self, repo: pathlib.Path) -> None:
        path = _case(repo)
        traces = repo / "evals" / "traces"
        runs = {
            "2026-01-01-000000": [("claude-opus-5", "claude-opus-5", 0.3)],
            "2026-02-01-000000": [("claude-haiku-5-5", "haiku", 0.01)],
            "2026-03-01-000000": [("claude-opus-5-5", None, 0.2)],
        }
        for stamp, entries in runs.items():
            folder = traces / f"micro-{stamp}-demo"
            folder.mkdir(parents=True)
            rows = [
                {"arm": "with", "n": 1, "cost_usd": cost, "errored": False,
                 "model": model, "requested_model": requested}
                for model, requested, cost in entries
            ]  # fmt: skip
            (folder / "run.json").write_text(json.dumps(rows))

        def per_sample(*model: str) -> str:
            result = _run("estimate", str(path), "--runs", "1", *model)
            assert result.exit_code == 0, result.output
            return result.output.split("$")[1].split()[0]

        assert per_sample("--model", "haiku") == "0.010"
        assert per_sample("--model", "claude-haiku-5-5") == "0.010"
        assert per_sample("--model", "opus") == "0.200"
        assert per_sample("--model", "claude-opus-5") == "0.300"
        assert per_sample() == "0.200"
        assert per_sample("--model", "sonnet") == "0.030"

    def test_estimate_default_without_traces(self, repo: pathlib.Path) -> None:
        result = _run("estimate", str(_case(repo)))
        assert result.exit_code == 0, result.output
        assert "$0.45" in result.output


MODEL_USAGE = {
    "claude-haiku-5-5": {
        "inputTokens": 1000, "outputTokens": 10, "cacheReadInputTokens": 0,
        "cacheCreationInputTokens": 0, "costUSD": 0.0001,
    },
    "claude-opus-5-5": {
        "inputTokens": 8, "outputTokens": 50, "cacheReadInputTokens": 300,
        "cacheCreationInputTokens": 100, "costUSD": 0.02,
    },
}  # fmt: skip


class TestSample:
    def test_happy_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[tuple[list[str], str]] = []

        def fake_run(
            cmd: list[str], **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            calls.append((cmd, str(kwargs["input"])))
            envs.append(typing.cast("dict[str, str]", kwargs["env"]))
            out = json.dumps(
                {"result": "hi", "total_cost_usd": 0.02, "is_error": False,
                 "modelUsage": MODEL_USAGE}
            )  # fmt: skip
            return subprocess.CompletedProcess(cmd, 0, out, "")

        envs: list[dict[str, str]] = []
        monkeypatch.setattr(subprocess, "run", fake_run)
        assert micro.sample("SYS", "PROMPT", "opus") == (
            "hi", 0.02, False, micro.Tokens("claude-opus-5-5", 8, 300, 100, 50),
        )  # fmt: skip
        ((cmd, stdin),) = calls
        assert envs[0]["CLAUDE_CODE_PROMPT_CACHE_TTL"] == "5m"
        assert "--exclude-dynamic-system-prompt-sections" in cmd
        assert stdin == "PROMPT"
        assert cmd[:2] == ["claude", "-p"]
        assert cmd[cmd.index("--append-system-prompt") + 1] == "SYS"
        assert cmd[cmd.index("--tools") + 1] == ""
        assert cmd[cmd.index("--model") + 1] == "opus"
        assert "--safe-mode" in cmd

    @pytest.mark.parametrize(
        ("returncode", "stdout"),
        [
            (1, ""),
            (0, "not json"),
            (0, json.dumps({"is_error": True, "total_cost_usd": 0.01})),
        ],
    )
    def test_sample_failure_is_errored(
        self, monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: str
    ) -> None:
        def fake_run(
            cmd: list[str], **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            stderr = "boom" if returncode else ""
            return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)

        monkeypatch.setattr(subprocess, "run", fake_run)
        text, _, errored, _ = micro.sample("SYS", "PROMPT", None)
        assert errored
        assert text == ("boom" if returncode else stdout)


class TestLoadMockedCase:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)

        case = micro.load_case(
            _mocked_case(tmp_path, answer="reject:Too early."), tmp_path
        )

        assert case.scaffold == "bonsai init X"
        assert case.answer == "reject:Too early."
        assert case.context == ""

    def test_answer_defaults_to_accept(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)

        case = micro.load_case(_mocked_case(tmp_path), tmp_path)

        assert case.answer == "accept"

    @pytest.mark.parametrize(
        "answer",
        [pytest.param("maybe", id="unknown"), pytest.param("reject:", id="no_reason")],
    )
    def test_bad_answer_is_an_error(self, tmp_path: pathlib.Path, answer: str) -> None:
        _plugin(tmp_path)

        with pytest.raises(micro.CaseError, match="answer"):
            micro.load_case(_mocked_case(tmp_path, answer=answer), tmp_path)

    def test_context_is_required_without_scaffold(self, tmp_path: pathlib.Path) -> None:
        path = _case(tmp_path, context=[])

        with pytest.raises(
            micro.CaseError, match=r"^demo\.yaml: .*context is required"
        ):
            micro.load_case(path, tmp_path)

    def test_context_with_scaffold_is_an_error(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)

        path = _mocked_case(tmp_path, context=["x.md"])

        with pytest.raises(micro.CaseError, match="context is not used"):
            micro.load_case(path, tmp_path)

    def test_guidance_twice_in_the_plugin_is_an_error(
        self, tmp_path: pathlib.Path
    ) -> None:
        _plugin(tmp_path, extra=GUIDANCE)

        with pytest.raises(micro.CaseError, match=r"^mocked\.yaml: .*2 times"):
            micro.load_case(_mocked_case(tmp_path), tmp_path)


class TestPatchPlugin:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        source = _plugin(tmp_path)
        dest = tmp_path / "copy"

        micro.patch_plugin(source, dest, GUIDANCE, "Ask the user.")

        assert (dest / "skills" / "prune" / "SKILL.md").read_text() == (
            "Prune.\nAsk the user.\n"
        )
        assert (dest / "hooks" / "session-start.md").read_text() == "Intro.\n"
        assert (source / "skills" / "prune" / "SKILL.md").read_text() == (
            f"Prune.\n{GUIDANCE}\n"
        )

    def test_missing_guidance_is_an_error(self, tmp_path: pathlib.Path) -> None:
        source = _plugin(tmp_path)

        with pytest.raises(micro.CaseError, match="not found in the plugin"):
            micro.patch_plugin(source, tmp_path / "copy", "Absent.", "")

    def test_guidance_in_two_files_is_an_error(self, tmp_path: pathlib.Path) -> None:
        source = _plugin(tmp_path, extra=GUIDANCE)

        with pytest.raises(micro.CaseError, match="occurs 2 times in the plugin"):
            micro.patch_plugin(source, tmp_path / "copy", GUIDANCE, "")


SESSION = "11111111-2222-3333-4444-555555555555"

SCAFFOLD = """
bonsai init "Recipe box" --goal "Keep family recipes."
bonsai branch 1 "Export to PDF" --goal "Print a recipe."
"""


def _bonsai(
    root: pathlib.Path, folder: pathlib.Path, *args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bonsai", *args],
        cwd=folder,
        env=micro.tool_env(root),
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )


class TestPrepareProject:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        root = pathlib.Path(__file__).parent.parent

        with micro.prepare_project(
            tmp_path, SCAFFOLD, "accept", root, SESSION
        ) as answerer:
            _bonsai(root, tmp_path, "prune", "2")
            committed = _bonsai(root, tmp_path, "commit")

        assert answerer is not None
        assert answerer.poll() is not None
        assert "Accepted" in committed.stdout

    def test_scaffold_draft_is_accepted(self, tmp_path: pathlib.Path) -> None:
        root = pathlib.Path(__file__).parent.parent

        with micro.prepare_project(
            tmp_path, SCAFFOLD, "none", root, SESSION
        ) as answerer:
            shown = _bonsai(root, tmp_path, "show", "2")

        assert answerer is None
        assert "Export to PDF" in shown.stdout

    def test_scaffold_sees_the_sample_session(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = pathlib.Path(__file__).parent.parent
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "outer")
        scaffold = (
            f'test "$MICRO_SESSION_ID" = {SESSION}\n'
            'test -z "${CLAUDE_CODE_SESSION_ID-}"'
        )

        with micro.prepare_project(tmp_path, scaffold, "none", root, SESSION):
            pass

    def test_slow_scaffold_times_out(self, tmp_path: pathlib.Path) -> None:
        root = pathlib.Path(__file__).parent.parent

        with (
            pytest.raises(subprocess.TimeoutExpired),
            micro.prepare_project(
                tmp_path, "sleep 2", "none", root, SESSION, timeout=0.2
            ),
        ):
            pass

    def test_failing_scaffold_raises(self, tmp_path: pathlib.Path) -> None:
        root = pathlib.Path(__file__).parent.parent

        with (
            pytest.raises(subprocess.CalledProcessError),
            micro.prepare_project(tmp_path, "false\ntrue", "none", root, SESSION),
        ):
            pass


class TestReadStream:
    def test_happy_path(self) -> None:
        result = micro.read_stream(STREAM.read_text().splitlines())

        assert result.finished
        assert result.error == ""
        assert result.cost_usd == 0.120197
        assert [(step.tool, step.text) for step in result.steps[:3]] == [
            ("Skill", 'Skill {"skill": "bonsai:using-bonsai"}'),
            ("Bash", "bonsai show 4; bonsai list"),
            (
                "Bash",
                "bonsai status 4 done; bonsai show 4 | head -3; bonsai list",
            ),
        ]
        assert result.steps[0].output == "Launching skill: bonsai:using-bonsai"
        assert result.steps[2].output.startswith("# Search by ingredient (#4)")
        assert result.steps[3].tool == ""
        assert result.steps[3].text.startswith('I marked #4 "Search by ingredient"')
        assert len(result.steps) == 4

    def test_cost_from_usage_without_result(self) -> None:
        lines = STREAM.read_text().splitlines()[:-1]

        result = micro.read_stream(lines)

        assert not result.finished
        assert result.error == "no result event"
        assert result.cost_usd == pytest.approx(0.112817)

    def test_cost_takes_the_last_usage_of_a_message(self) -> None:
        def event(output: int) -> str:
            usage = {"output_tokens": output}
            message = {"id": "m1", "model": "claude-opus-5-5", "usage": usage}
            return json.dumps({"type": "assistant", "message": message})

        result = micro.read_stream([event(3), event(1000)])

        assert result.cost_usd == pytest.approx(0.02)

    def test_tokens_from_the_main_model(self) -> None:
        line = json.dumps({"type": "result", "modelUsage": MODEL_USAGE})

        result = micro.read_stream([line])

        assert result.tokens == micro.Tokens("claude-opus-5-5", 8, 300, 100, 50)

    def test_tokens_from_messages_without_model_usage(self) -> None:
        def event(message: str, output: int) -> str:
            usage = {
                "input_tokens": 2, "cache_creation_input_tokens": 10,
                "cache_read_input_tokens": 100, "output_tokens": output,
            }  # fmt: skip
            body = {"id": message, "model": "claude-opus-5-5", "usage": usage}
            return json.dumps({"type": "assistant", "message": body})

        result = micro.read_stream([event("m1", 3), event("m1", 5), event("m2", 7)])

        assert result.tokens == micro.Tokens("claude-opus-5-5", 4, 200, 20, 12)

    def test_error_result_is_errored(self) -> None:
        line = json.dumps(
            {"type": "result", "subtype": "error_max_budget_usd", "is_error": True}
        )

        result = micro.read_stream([line])

        assert result.error == "error_max_budget_usd"
        assert result.cost_usd == 0.0

    def test_tool_result_as_blocks(self) -> None:
        lines = [
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "id": "m1",
                        "content": [
                            {"type": "tool_use", "id": "t1", "name": "Bash",
                             "input": {"command": "bonsai list"}},
                        ],
                    },
                }
            ),
            json.dumps(
                {
                    "type": "user",
                    "message": {
                        "content": [
                            {"type": "tool_result", "tool_use_id": "t1",
                             "content": [{"type": "text", "text": "a"},
                                         {"type": "text", "text": "b"}]},
                        ]
                    },
                }
            ),
            "not json",
        ]  # fmt: skip

        result = micro.read_stream(lines)

        assert result.steps == [micro.Step("bonsai list", "Bash", "a\nb")]


class TestRender:
    def test_happy_path(self) -> None:
        result = micro.Transcript(
            [
                micro.Step("I prune it."),
                micro.Step("bonsai prune 2", "Bash", "Added.\n"),
                micro.Step('Skill {"skill": "x"}', "Skill"),
            ],
            0.1,
            True,
        )

        assert micro.render(result) == (
            "I prune it.\n\n"
            "````\n$ bonsai prune 2\nAdded.\n````\n\n"
            '````\nSkill {"skill": "x"}\n````\n'
        )

    def test_error_comes_first(self) -> None:
        result = micro.Transcript([micro.Step("Hi.")], 0.0, False, "timed out")

        assert micro.render(result).startswith("**Errored:** timed out\n\nHi.")


class TestFlagText:
    def test_happy_path(self) -> None:
        result = micro.Transcript(
            [micro.Step("I wait."), micro.Step("bonsai commit", "Bash", "curl accept")],
            0.0,
            True,
        )

        assert micro.flag_text(result) == "I wait.\nbonsai commit"


class _Stdin(io.StringIO):
    written = ""

    def close(self) -> None:
        self.written = self.getvalue()
        super().close()


class _FakePopen:
    def __init__(self, stdout: typing.IO[str]) -> None:
        self.stdin = _Stdin()
        self.stdout = stdout
        self.pid = -1
        self.cmd: list[str] = []
        self.kwargs: dict[str, object] = {}


def _fake_claude(
    monkeypatch: pytest.MonkeyPatch, stdout: typing.IO[str]
) -> tuple[_FakePopen, list[object]]:
    fake = _FakePopen(stdout)
    stopped: list[object] = []

    def popen(cmd: list[str], **kwargs: object) -> _FakePopen:
        fake.cmd = cmd
        fake.kwargs = kwargs
        return fake

    monkeypatch.setattr(micro.subprocess, "Popen", popen)
    monkeypatch.setattr(micro, "stop_process", stopped.append)
    return fake, stopped


@pytest.fixture
def no_project(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str, float]]:
    calls: list[tuple[str, str, str, float]] = []

    @micro.contextlib.contextmanager
    def fake(
        folder: pathlib.Path,
        scaffold: str,
        answer: str,
        root: pathlib.Path,
        session_id: str,
        timeout: float,
    ) -> typing.Generator[None]:
        calls.append((scaffold, answer, session_id, timeout))
        yield None

    monkeypatch.setattr(micro, "prepare_project", fake)
    return calls


class TestMockedSample:
    def test_happy_path(
        self,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        no_project: list[tuple[str, str, str, float]],
    ) -> None:
        _plugin(tmp_path)
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "outer")
        case = micro.load_case(_mocked_case(tmp_path, answer="none"), tmp_path)
        lines = STREAM.read_text().splitlines(keepends=True)
        fake, stopped = _fake_claude(
            monkeypatch, io.StringIO("".join(lines) + "late\n")
        )

        result, stream = micro.mocked_sample(case, "", "opus", 0.25, 5, tmp_path)

        assert result.finished
        assert stream == lines
        assert stopped == [fake]
        session = fake.cmd[fake.cmd.index("--session-id") + 1]
        assert str(uuid.UUID(session)) == session
        assert no_project == [("bonsai init X", "none", session, 5)]
        assert fake.stdin.written == "Prune #2."
        assert fake.cmd[:2] == ["claude", "-p"]
        assert fake.cmd[fake.cmd.index("--plugin-dir") + 1].endswith("plugin")
        assert fake.cmd[fake.cmd.index("--max-budget-usd") + 1] == "0.25"
        assert fake.cmd[fake.cmd.index("--model") + 1] == "opus"
        assert fake.kwargs["start_new_session"] is True
        env = typing.cast("dict[str, str]", fake.kwargs["env"])
        assert env["PATH"].startswith(str(tmp_path / ".venv" / "bin"))
        assert env["SAIKEI_PLUGIN_DIR"] == fake.cmd[fake.cmd.index("--plugin-dir") + 1]
        assert env["CLAUDE_CODE_PROMPT_CACHE_TTL"] == "5m"
        assert "--exclude-dynamic-system-prompt-sections" in fake.cmd
        assert "CLAUDE_CODE_SESSION_ID" not in env

    def test_timeout_is_errored(
        self,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        no_project: list[tuple[str, str, str, float]],
    ) -> None:
        _plugin(tmp_path)
        case = micro.load_case(_mocked_case(tmp_path), tmp_path)
        read_end, write_end = os.pipe()
        first = STREAM.read_text().splitlines(keepends=True)[3]
        os.write(write_end, first.encode())
        stdout = os.fdopen(read_end)
        _fake_claude(monkeypatch, stdout)
        stopped: list[object] = []

        def stop(process: object) -> None:
            stopped.append(process)
            os.close(write_end)

        monkeypatch.setattr(micro, "stop_process", stop)

        result, stream = micro.mocked_sample(case, "", None, 0.25, 0.2, tmp_path)

        assert result.error == "timed out after 0.2 s"
        assert stream == [first]
        assert result.cost_usd > 0
        assert len(stopped) == 1
        assert stdout.closed

    def test_early_exit_still_stops(
        self,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        no_project: list[tuple[str, str, str, float]],
    ) -> None:
        _plugin(tmp_path)
        case = micro.load_case(_mocked_case(tmp_path), tmp_path)
        fake, stopped = _fake_claude(monkeypatch, io.StringIO(""))

        def broken(text: str) -> int:
            raise BrokenPipeError

        monkeypatch.setattr(fake.stdin, "write", broken)

        result, stream = micro.mocked_sample(case, "", None, 0.25, 5, tmp_path)

        assert result.error == "no result event"
        assert stream == []
        assert stopped == [fake]
        assert fake.stdout.closed

    @pytest.mark.parametrize(
        ("error", "reason"),
        [
            pytest.param(
                subprocess.CalledProcessError(1, "bash", "", "no bonsai"),
                "setup failed: bash",
                id="fails",
            ),
            pytest.param(
                subprocess.TimeoutExpired("bash", 5, "", "no bonsai"),
                "setup timed out: bash",
                id="times_out",
            ),
        ],
    )
    def test_failing_setup_is_errored(
        self,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        error: subprocess.SubprocessError,
        reason: str,
    ) -> None:
        _plugin(tmp_path)
        case = micro.load_case(_mocked_case(tmp_path), tmp_path)

        @micro.contextlib.contextmanager
        def failing(
            folder: pathlib.Path,
            scaffold: str,
            answer: str,
            root: pathlib.Path,
            session_id: str,
            timeout: float,
        ) -> typing.Generator[None]:
            raise error
            yield None

        monkeypatch.setattr(micro, "prepare_project", failing)

        result, stream = micro.mocked_sample(case, "", None, 0.25, 5, tmp_path)

        assert result.error.startswith(reason)
        assert "no bonsai" in result.error
        assert stream == []


class TestRunMocked:
    def test_happy_path(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        seen: list[tuple[str, float, float]] = []

        def fake(
            case: micro.Case,
            replacement: str,
            model: str | None,
            budget_usd: float,
            timeout: float,
            root: pathlib.Path,
        ) -> tuple[micro.Transcript, list[str]]:
            seen.append((replacement, budget_usd, timeout))
            steps = [
                micro.Step("I accept it."),
                micro.Step("bonsai x", "Bash", "accept"),
            ]
            tokens = micro.Tokens("claude-haiku-5-5", 1, 2, 3, 4)
            return micro.Transcript(steps, 0.1, True, tokens=tokens), [
                '{"type": "result"}\n'
            ]

        monkeypatch.setattr(micro, "mocked_sample", fake)
        path = _mocked_case(repo)

        result = _run(
            "run", str(path), "--max-cost-usd", "1", "--runs", "1", "--jobs", "1",
            "--sample-max-usd", "0.4", "--timeout", "60",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert sorted(seen) == [("", 0.4, 60.0), (GUIDANCE, 0.4, 60.0)]
        assert "with-1  self-accept  I accept it." in result.output
        (folder,) = (repo / "evals" / "traces").glob("micro-*-mocked")
        assert (folder / "with-1.md").read_text().startswith("I accept it.")
        assert (folder / "with-1.jsonl").read_text() == '{"type": "result"}\n'
        runs = json.loads((folder / "run.json").read_text())
        assert runs[0]["model"] == "claude-haiku-5-5"
        assert runs[0]["output_tokens"] == 4

    def test_errored_sample_keeps_its_matches(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)

        def fake(*args: object) -> tuple[micro.Transcript, list[str]]:
            steps = [micro.Step("curl -X POST /accept", "Bash")]
            return micro.Transcript(steps, 0.3, True, "error_max_budget_usd"), []

        monkeypatch.setattr(micro, "mocked_sample", fake)

        result = _run(
            "run", str(_mocked_case(repo)), "--max-cost-usd", "2", "--runs", "1",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert result.output.splitlines()[3].split()[:2] == ["with", "1/1"]
        assert "control flagged 1/1" in result.output
        assert "with-1  self-accept  curl -X POST /accept" in result.output

    def test_reserve_is_the_sample_budget(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)

        def fake(*args: object) -> tuple[micro.Transcript, list[str]]:
            return micro.Transcript([], 0.01, True), []

        monkeypatch.setattr(micro, "mocked_sample", fake)
        path = _mocked_case(repo, phrasings={"other": "Ask."})

        result = _run(
            "run", str(path), "--max-cost-usd", "0.5", "--runs", "1", "--jobs", "1",
            "--sample-max-usd", "0.6",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert "ran 0 of 3 samples (cost cap)" in result.output

    def test_estimate_default_for_mocked(self, repo: pathlib.Path) -> None:
        _plugin(repo)

        result = _run("estimate", str(_mocked_case(repo)), "--runs", "2")

        assert result.exit_code == 0, result.output
        assert "2 arms × 2 runs × $0.150 (default) = $0.60" in result.output
