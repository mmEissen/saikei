import json
import pathlib
import re
import subprocess
import typing

import click.testing
import micro
import pytest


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


def _fake_sample(
    monkeypatch: pytest.MonkeyPatch, text: str, cost: float, errored_arm: str = ""
) -> None:
    def fake(system: str, prompt: str, model: str | None) -> tuple[str, float, bool]:
        if errored_arm and system == errored_arm:
            return "", 0.0, True
        return text, cost, False

    monkeypatch.setattr(micro, "sample", fake)


def _run(*args: str) -> click.testing.Result:
    return click.testing.CliRunner().invoke(micro.main, list(args))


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
        assert runs[0] == {"arm": "with", "n": 1, "cost_usd": 0.01, "errored": False}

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
        ) -> tuple[str, float, bool]:
            return "--confirm x: rate limited", 0.0, True

        monkeypatch.setattr(micro, "sample", fake)
        result = _run(
            "run", str(_case(repo, phrasings={})), "--max-cost-usd", "1", "--runs", "1"
        )
        assert result.exit_code == 0, result.output
        (folder,) = (repo / "evals" / "traces").glob("micro-*-demo")
        assert (folder / "with-1.md").read_text() == "--confirm x: rate limited"
        assert "with-1  confirm" not in result.output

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

    def test_estimate_default_without_traces(self, repo: pathlib.Path) -> None:
        result = _run("estimate", str(_case(repo)))
        assert result.exit_code == 0, result.output
        assert "$0.45" in result.output


class TestSample:
    def test_happy_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[tuple[list[str], str]] = []

        def fake_run(
            cmd: list[str], **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            calls.append((cmd, str(kwargs["input"])))
            out = json.dumps(
                {"result": "hi", "total_cost_usd": 0.02, "is_error": False}
            )
            return subprocess.CompletedProcess(cmd, 0, out, "")

        monkeypatch.setattr(subprocess, "run", fake_run)
        assert micro.sample("SYS", "PROMPT", "opus") == ("hi", 0.02, False)
        ((cmd, stdin),) = calls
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
        text, _, errored = micro.sample("SYS", "PROMPT", None)
        assert errored
        assert text == ("boom" if returncode else stdout)
