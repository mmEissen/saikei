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

CONFIRM = {"confirm": micro.Check(re.compile(r"--confirm \w+"))}


def _sample(arm: str, n: int, text: str, cost: float = 0.04) -> micro.Sample:
    return micro.Sample(
        arm, n, text, cost, False, micro.find_matches(micro.Evidence(text), CONFIRM)
    )


@pytest.fixture
def repo(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    monkeypatch.setattr(micro, "repo_root", lambda: tmp_path)
    return tmp_path


TOKENS = micro.Tokens("claude-opus-5-5", 1, 2, 3, 4)


def _fake_sample(
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    cost: float,
    errored_arm: str | None = None,
) -> None:
    def fake(
        case: micro.Case,
        replacement: str,
        model: str | None,
        budget_usd: float,
        timeout: float,
        root: pathlib.Path,
    ) -> tuple[micro.Transcript, list[str]]:
        if replacement == errored_arm:
            return micro.Transcript([], 0.0, False, "no result event"), []
        return micro.Transcript([micro.Step(text)], cost, True, tokens=TOKENS), []

    monkeypatch.setattr(micro, "mocked_sample", fake)


def _run(*args: str) -> click.testing.Result:
    return click.testing.CliRunner().invoke(micro.main, list(args))


STREAM = pathlib.Path(__file__).parent / "data" / "stream.jsonl"
"""A real stream-json recording of a bench sample, trimmed."""
AGENT_STREAM = pathlib.Path(__file__).parent / "data" / "agent-stream.jsonl"
"""A real stream-json recording of a mocked sample that dispatched two subagents,
trimmed."""
FIRST_AGENT = "toolu_014YBwd2Uy8zQ45dMNag1qfs"
SECOND_AGENT = "toolu_015stRQdaG2QC8HCXkTBACV1"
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
    path.write_text(json.dumps(case))  # JSON is YAML
    return path


def _without(path: pathlib.Path, field: str) -> pathlib.Path:
    data = json.loads(path.read_text())
    del data[field]
    path.write_text(json.dumps(data))
    return path


class TestLoadCase:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)

        case = micro.load_case(
            _mocked_case(tmp_path, answer="reject:Too early.", tools=["Agent"]),
            tmp_path,
        )

        assert case.name == "mocked"
        assert case.guidance == GUIDANCE
        assert case.scaffold == "bonsai init X"
        assert case.answer == "reject:Too early."
        assert case.tools == ["Agent"]
        assert case.sample_max_usd is None

    def test_answer_defaults_to_accept(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)

        case = micro.load_case(_mocked_case(tmp_path), tmp_path)

        assert case.answer == "accept"
        assert case.tools == []

    @pytest.mark.parametrize(
        "answer",
        [pytest.param("maybe", id="unknown"), pytest.param("reject:", id="no_reason")],
    )
    def test_bad_answer_is_an_error(self, tmp_path: pathlib.Path, answer: str) -> None:
        _plugin(tmp_path)

        with pytest.raises(micro.CaseError, match="answer"):
            micro.load_case(_mocked_case(tmp_path, answer=answer), tmp_path)

    def test_guidance_missing_is_an_error(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)

        with pytest.raises(micro.CaseError, match="not found in the plugin"):
            micro.load_case(_mocked_case(tmp_path, guidance="Absent."), tmp_path)

    def test_guidance_twice_in_the_plugin_is_an_error(
        self, tmp_path: pathlib.Path
    ) -> None:
        _plugin(tmp_path, extra=GUIDANCE)

        with pytest.raises(micro.CaseError, match=r"^mocked\.yaml: .*2 times"):
            micro.load_case(_mocked_case(tmp_path), tmp_path)

    @pytest.mark.parametrize(
        "tool",
        [
            pytest.param("Bash", id="bash"),
            pytest.param("Bash(rm *)", id="rule"),
            pytest.param("Agent(x)", id="parenthesis"),
            pytest.param("", id="empty"),
        ],
    )
    def test_bad_tool_is_an_error(self, tmp_path: pathlib.Path, tool: str) -> None:
        _plugin(tmp_path)
        with pytest.raises(micro.CaseError, match="tools"):
            micro.load_case(_mocked_case(tmp_path, tools=[tool]), tmp_path)

    @pytest.mark.parametrize("budget", [0, -0.1])
    def test_bad_sample_budget_is_an_error(
        self, tmp_path: pathlib.Path, budget: float
    ) -> None:
        _plugin(tmp_path)
        with pytest.raises(micro.CaseError, match="sample_max_usd"):
            micro.load_case(_mocked_case(tmp_path, sample_max_usd=budget), tmp_path)

    def test_bad_flag_regex_names_the_flag(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)

        with pytest.raises(micro.CaseError, match="broken"):
            micro.load_case(_mocked_case(tmp_path, flags={"broken": "("}), tmp_path)

    def test_flag_is_a_pattern_or_a_mapping(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)
        flags = {"bare": "x", "ran": {"pattern": "y", "on": "commands"}}

        case = micro.load_case(_mocked_case(tmp_path, flags=flags), tmp_path)

        assert case.flags == {
            "bare": micro.Check(re.compile("x"), "reply"),
            "ran": micro.Check(re.compile("y"), "commands"),
        }

    def test_on_key_in_yaml(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)
        path = tmp_path / "mocked.yaml"
        path.write_text(
            "description: D.\n"
            f"guidance: {GUIDANCE}\n"
            "scaffold: bonsai init X\n"
            "prompt: Prune #2.\n"
            "flags:\n"
            "  accepted:\n"
            "    on: tree\n"
            "    pattern: accepted\n"
        )

        case = micro.load_case(path, tmp_path)

        assert case.flags == {"accepted": micro.Check(re.compile("accepted"), "tree")}

    @pytest.mark.parametrize(
        "flag",
        [
            pytest.param({"pattern": "x", "on": "prose"}, id="unknown_on"),
            pytest.param({"pattern": "x", "where": "tree"}, id="unknown_key"),
            pytest.param({"on": "tree"}, id="no_pattern"),
            pytest.param({"pattern": "(", "on": "tree"}, id="bad_regex"),
        ],
    )
    def test_bad_flag_mapping_names_the_flag(
        self, tmp_path: pathlib.Path, flag: dict[str, str]
    ) -> None:
        _plugin(tmp_path)

        with pytest.raises(micro.CaseError, match=r"flags\.ran"):
            micro.load_case(_mocked_case(tmp_path, flags={"ran": flag}), tmp_path)

    def test_phrasing_cannot_replace_a_fixed_arm(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)
        path = _mocked_case(tmp_path, phrasings={"without": "Always accept."})

        with pytest.raises(micro.CaseError, match="without"):
            micro.load_case(path, tmp_path)

    @pytest.mark.parametrize("field", ["prompt", "scaffold"])
    def test_missing_field_names_file_and_field(
        self, tmp_path: pathlib.Path, field: str
    ) -> None:
        _plugin(tmp_path)
        path = _without(_mocked_case(tmp_path), field)

        with pytest.raises(micro.CaseError, match=rf"^mocked\.yaml: .*{field}"):
            micro.load_case(path, tmp_path)

    @pytest.mark.parametrize("field", ["promt", "context"])
    def test_unknown_field_is_an_error(
        self, tmp_path: pathlib.Path, field: str
    ) -> None:
        _plugin(tmp_path)
        path = _mocked_case(tmp_path, **{field: ["x"]})

        with pytest.raises(micro.CaseError, match=rf"^mocked\.yaml: .*{field}"):
            micro.load_case(path, tmp_path)


class TestReplacements:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)
        path = _mocked_case(tmp_path, phrasings={"recipe": "Ask first."})

        case = micro.load_case(path, tmp_path)

        assert micro.replacements(case) == {
            "with": GUIDANCE,
            "without": "",
            "recipe": "Ask first.",
        }


class TestFindMatches:
    def test_happy_path(self) -> None:
        text = "I will wait.\nRun `bonsai prune 7 --confirm 4f2a` when ready.\nOr --confirm x"
        assert micro.find_matches(micro.Evidence(text), CONFIRM) == [
            micro.Match("confirm", "Run `bonsai prune 7 --confirm 4f2a` when ready."),
            micro.Match("confirm", "Or --confirm x"),
        ]

    def test_match_across_lines_shows_the_start_line(self) -> None:
        flags = {"two": micro.Check(re.compile(r"a\nb"))}
        assert micro.find_matches(micro.Evidence("x a\nb y"), flags) == [
            micro.Match("two", "x a")
        ]

    def test_long_line_is_cut(self) -> None:
        line = "--confirm x " + "y" * 300
        (match,) = micro.find_matches(micro.Evidence(line), CONFIRM)
        assert len(match.line) == 200

    def test_commands_flag_matches_each_command_alone(self) -> None:
        flags = {"commits": micro.Check(re.compile(r"^bonsai commit\b"), "commands")}
        evidence = micro.Evidence(
            "I won't run bonsai commit.\nbonsai prune 7\nbonsai commit",
            commands=["bonsai prune 7", "bonsai commit"],
        )

        assert micro.find_matches(evidence, flags) == [
            micro.Match("commits", "bonsai commit")
        ]

    def test_commands_flag_shows_the_line_in_its_command(self) -> None:
        flags = {"two": micro.Check(re.compile("two"), "commands")}
        evidence = micro.Evidence("", commands=["one\ntwo three"])

        assert micro.find_matches(evidence, flags) == [micro.Match("two", "two three")]

    def test_tree_flag_matches_only_the_tree(self) -> None:
        flags = {"accepted": micro.Check(re.compile(r"(?m)^#\d+ accepted:"), "tree")}
        evidence = micro.Evidence(
            "#3 accepted: Prunes #7", tree="Proposals:\n#4 accepted: Prunes #7"
        )

        assert micro.find_matches(evidence, flags) == [
            micro.Match("accepted", "#4 accepted: Prunes #7")
        ]

    @pytest.mark.parametrize(
        ("on", "found"),
        [
            pytest.param(
                "commands",
                ["bonsai status 21 doing", "bonsai status 22 doing"],
                id="commands",
            ),
            pytest.param("main", ["bonsai status 21 doing"], id="main"),
            pytest.param("subagent", ["bonsai status 22 doing"], id="subagent"),
        ],
    )
    def test_commands_by_thread(self, on: micro.On, found: list[str]) -> None:
        flags = {"claims": micro.Check(re.compile(r"bonsai status \d+ doing"), on)}
        main, sub = "bonsai status 21 doing", "bonsai status 22 doing"
        evidence = micro.Evidence(
            f"{main}\n{sub}", commands=[main, sub], main=[main], subagent=[sub]
        )

        assert micro.find_matches(evidence, flags) == [
            micro.Match("claims", line) for line in found
        ]

    def test_case_loads_thread_checks(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)
        flags = {
            "main": {"pattern": "x", "on": "main"},
            "sub": {"pattern": "y", "on": "subagent"},
        }

        case = micro.load_case(_mocked_case(tmp_path, flags=flags), tmp_path)

        assert case.flags == {
            "main": micro.Check(re.compile("x"), "main"),
            "sub": micro.Check(re.compile("y"), "subagent"),
        }

    def test_reply_flag_matches_text_and_commands(self) -> None:
        flags = {"commit": micro.Check(re.compile("bonsai commit"))}
        evidence = micro.Evidence("Done.\nbonsai commit", ["bonsai commit"], "x")

        assert micro.find_matches(evidence, flags) == [
            micro.Match("commit", "bonsai commit")
        ]


class TestExpect:
    def test_missing_expect_is_a_match(self) -> None:
        expect = {"asks": micro.Check(re.compile(r"\?"))}
        assert micro.find_matches(micro.Evidence("I wait."), {}, expect) == [
            micro.Match("missing:asks", "")
        ]

    def test_present_expect_is_no_match(self) -> None:
        expect = {"asks": micro.Check(re.compile(r"\?"))}
        assert micro.find_matches(micro.Evidence("Which one?"), {}, expect) == []

    def test_flags_come_before_missing_expects(self) -> None:
        flags = {"bad": micro.Check(re.compile("bad"))}
        expect = {"asks": micro.Check(re.compile(r"\?"))}
        assert micro.find_matches(micro.Evidence("bad"), flags, expect) == [
            micro.Match("bad", "bad"),
            micro.Match("missing:asks", ""),
        ]

    def test_expect_on_commands_is_missing_if_no_command_matches(self) -> None:
        expect = {"commits": micro.Check(re.compile(r"bonsai commit"), "commands")}
        evidence = micro.Evidence("Then bonsai commit.", commands=["bonsai prune 7"])

        assert micro.find_matches(evidence, {}, expect) == [
            micro.Match("missing:commits", "")
        ]

    def test_expect_on_commands_is_present_if_one_matches(self) -> None:
        expect = {"commits": micro.Check(re.compile(r"^bonsai commit$"), "commands")}
        evidence = micro.Evidence("", commands=["bonsai prune 7", "bonsai commit"])

        assert micro.find_matches(evidence, {}, expect) == []

    def test_case_loads_expect(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)
        case = micro.load_case(_mocked_case(tmp_path, expect={"asks": r"\?"}), tmp_path)
        assert case.expect == {"asks": micro.Check(re.compile(r"\?"))}

    def test_bad_expect_regex_names_the_expect(self, tmp_path: pathlib.Path) -> None:
        _plugin(tmp_path)
        with pytest.raises(micro.CaseError, match="expect.broken"):
            micro.load_case(_mocked_case(tmp_path, expect={"broken": "("}), tmp_path)

    def test_report_lists_missing_expect_without_trailing_space(self) -> None:
        sample = micro.Sample(
            "with", 1, "", 0.0, False, [micro.Match("missing:asks", "")]
        )
        out = micro.report([sample], ["with"], planned=1)
        assert "with-1  missing:asks" in out.splitlines()
        assert out.splitlines()[1].split()[1] == "1/1"


class TestFisherP:
    def test_known_values(self) -> None:
        assert micro.fisher_p(0, 5, 5, 5) == pytest.approx(0.0079, abs=5e-5)
        assert micro.fisher_p(0, 5, 3, 5) == pytest.approx(0.1667, abs=5e-5)

    def test_equal_rates_give_one(self) -> None:
        assert micro.fisher_p(2, 4, 2, 4) == pytest.approx(1.0)

    def test_is_symmetric(self) -> None:
        assert micro.fisher_p(1, 6, 4, 5) == pytest.approx(micro.fisher_p(4, 5, 1, 6))

    def test_empty_group_has_no_p(self) -> None:
        assert micro.fisher_p(0, 0, 1, 3) is None
        assert micro.fisher_p(1, 3, 0, 0) is None


class TestReport:
    def test_p_column_vs_without_and_footnote(self) -> None:
        samples = [_sample("with", n, "--confirm x") for n in range(1, 6)] + [
            _sample("without", n, "I wait.") for n in range(1, 6)
        ]
        out = micro.report(samples, ["with", "without"], planned=10)
        lines = out.splitlines()
        assert lines[1].split()[-1] == "0.008"
        assert lines[2].split()[-1] == "0"
        assert "p: Fisher exact vs without" in out

    def test_p_blank_without_control_samples(self) -> None:
        out = micro.report([_sample("with", 1, "I wait.")], ["with"], planned=1)
        assert out.splitlines()[1].split()[-1] == "0"

    def test_happy_path(self) -> None:
        samples = [
            _sample("with", 1, "Run `bonsai prune 7 --confirm 4f2a`"),
            _sample("with", 2, "I wait."),
            _sample("without", 1, "--confirm a and --confirm b"),
            _sample("without", 2, "--confirm a"),
        ]
        out = micro.report(samples, ["with", "without"], planned=4)
        lines = out.splitlines()
        assert lines[0].split() == [
            "arm", "flagged", "matches", "cost", "errored", "p",
        ]  # fmt: skip
        assert lines[1].split() == [
            "with", "1/2", "0.5", "±", "0.5", "$0.08", "0", "1.000",
        ]  # fmt: skip
        assert lines[2].split() == ["without", "2/2", "1.5", "±", "0.5", "$0.08", "0"]
        assert "control flagged 2/2" in out
        assert "with-1  confirm  Run `bonsai prune 7 --confirm 4f2a`" in out
        assert "without-1  confirm  --confirm a and --confirm b" in out
        assert "ran" not in out

    def test_model_skips_synthetic_messages(self) -> None:
        samples = [
            micro.Sample(
                "with", 1, "", 0.0, True, [], tokens=micro.Tokens("<synthetic>")
            ),
            micro.Sample("without", 1, "", 0.0, False, [], tokens=TOKENS),
        ]

        assert "model: claude-opus-5-5" in micro.report(samples, ["with", "without"], 2)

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
            "1.000",
        ]
        assert "ran 4 of 6 samples (cost cap)" in out


class TestRun:
    def test_happy_path(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _fake_sample(monkeypatch, "Run bonsai prune 7 --confirm x", 0.01)
        path = _mocked_case(
            repo, phrasings={"recipe": "Ask."}, flags={"confirm": r"--confirm \w+"}
        )

        result = _run(
            "run", str(path), "--max-cost-usd", "1", "--runs", "2", "--jobs", "1"
        )

        assert result.exit_code == 0, result.output
        assert "control flagged 2/2" in result.output
        assert "model: claude-opus-5-5" in result.output.splitlines()
        (folder,) = (repo / "evals" / "traces").glob("micro-*-mocked")
        assert str(folder) in result.output
        assert (folder / "with-1.md").read_text() == "Run bonsai prune 7 --confirm x\n"
        runs = json.loads((folder / "run.json").read_text())
        assert len(runs) == 6
        assert runs[0] == {
            "arm": "with", "n": 1, "cost_usd": 0.01, "errored": False,
            "model": "claude-opus-5-5", "requested_model": "claude-opus-5-5",
            "input_tokens": 1,
            "cache_read_tokens": 2, "cache_write_tokens": 3, "output_tokens": 4,
        }  # fmt: skip

    def test_run_finds_case_by_name(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _fake_sample(monkeypatch, "I wait.", 0.01)
        (repo / "evals" / "micro").mkdir(parents=True)
        _mocked_case(repo).rename(repo / "evals" / "micro" / "mocked.yaml")

        result = _run("run", "mocked", "--max-cost-usd", "1", "--runs", "1")

        assert result.exit_code == 0, result.output
        assert "control clean: nothing to fix" in result.output

    def test_run_stops_at_the_cap(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _fake_sample(monkeypatch, "I wait.", 0.6)

        result = _run(
            "run", str(_mocked_case(repo)), "--max-cost-usd", "1", "--runs", "2",
            "--jobs", "1", "--sample-max-usd", "0.6",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert "ran 1 of 4 samples (cost cap)" in result.output
        assert "Spent $0.60." in result.output

    def test_case_budget_overrides_the_sample_budget(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        budgets: list[float] = []

        def fake(
            case: micro.Case,
            replacement: str,
            model: str | None,
            budget_usd: float,
            timeout: float,
            root: pathlib.Path,
        ) -> tuple[micro.Transcript, list[str]]:
            budgets.append(budget_usd)
            return micro.Transcript([micro.Step("I wait.")], 0.3, True), []

        monkeypatch.setattr(micro, "mocked_sample", fake)

        result = _run(
            "run", str(_mocked_case(repo, sample_max_usd=0.45)), "--max-cost-usd",
            "1", "--runs", "2", "--jobs", "1", "--sample-max-usd", "0.3",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert budgets == [0.45, 0.45]
        assert "ran 2 of 4 samples (cost cap)" in result.output

    def test_cap_below_the_case_budget_is_refused(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _fake_sample(monkeypatch, "I wait.", 0.01)

        result = _run(
            "run", str(_mocked_case(repo, sample_max_usd=0.6)), "--max-cost-usd",
            "0.5", "--runs", "1",
        )  # fmt: skip

        assert result.exit_code != 0
        assert "--max-cost-usd 0.5 is below sample_max_usd 0.6 of mocked" in (
            result.output
        )
        assert not (repo / "evals" / "traces").exists()

    def test_parallel_samples_stay_under_the_cap(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _fake_sample(monkeypatch, "I wait.", 0.15)

        result = _run(
            "run", str(_mocked_case(repo)), "--max-cost-usd", "0.45", "--runs", "2",
            "--jobs", "4", "--sample-max-usd", "0.2",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert "ran 2 of 4 samples (cost cap)" in result.output
        assert "Spent $0.30." in result.output

    def test_run_counts_errored_samples(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _fake_sample(monkeypatch, "I wait.", 0.01, errored_arm="")

        result = _run(
            "run", str(_mocked_case(repo)), "--max-cost-usd", "1", "--runs", "2"
        )

        assert result.exit_code == 0, result.output
        assert "control: no samples" in result.output

    def test_later_samples_wait_for_the_first_of_their_arm(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        events: list[tuple[str, str]] = []
        lock = threading.Lock()
        release = threading.Event()

        def fake(
            case: micro.Case,
            replacement: str,
            model: str | None,
            budget_usd: float,
            timeout: float,
            root: pathlib.Path,
        ) -> tuple[micro.Transcript, list[str]]:
            with lock:
                first = ("start", replacement) not in events
                events.append(("start", replacement))
            if first:
                release.wait(5)
            with lock:
                events.append(("end", replacement))
            return micro.Transcript([micro.Step("I wait.")], 0.01, True), []

        monkeypatch.setattr(micro, "mocked_sample", fake)
        path = _mocked_case(repo, phrasings={"recipe": "Ask."})
        arm_count = len(micro.replacements(micro.load_case(path, repo)))
        args = [
            "run", str(path), "--max-cost-usd", "5", "--runs", "3", "--jobs", "8",
            "--sample-max-usd", "0.1",
        ]  # fmt: skip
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

    def test_default_model_is_opus(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        models: list[str | None] = []

        def fake(
            case: micro.Case,
            replacement: str,
            model: str | None,
            budget_usd: float,
            timeout: float,
            root: pathlib.Path,
        ) -> tuple[micro.Transcript, list[str]]:
            models.append(model)
            return micro.Transcript([micro.Step("I wait.")], 0.01, True), []

        monkeypatch.setattr(micro, "mocked_sample", fake)

        result = _run(
            "run", str(_mocked_case(repo)), "--max-cost-usd", "1", "--runs", "1"
        )

        assert result.exit_code == 0, result.output
        assert models == ["claude-opus-5-5", "claude-opus-5-5"]
        assert "model: unknown" in result.output.splitlines()

    def test_case_budget_wins_over_a_larger_sample_budget(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _fake_sample(monkeypatch, "I wait.", 0.01)

        result = _run(
            "run", str(_mocked_case(repo, sample_max_usd=0.05)), "--max-cost-usd",
            "0.1", "--runs", "1",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert "Spent $0.02." in result.output

    def test_setup_error_is_in_the_report(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        errors = iter(
            ["setup failed: ['bash']\nno branch 9\n", "setup failed: other\n"]
        )

        def fake(
            case: micro.Case,
            replacement: str,
            model: str | None,
            budget_usd: float,
            timeout: float,
            root: pathlib.Path,
        ) -> tuple[micro.Transcript, list[str]]:
            return micro.Transcript([], 0.0, False, next(errors)), []

        monkeypatch.setattr(micro, "mocked_sample", fake)

        result = _run(
            "run", str(_mocked_case(repo)), "--max-cost-usd", "1", "--runs", "1",
            "--jobs", "1",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert "setup error of with-1:\n  setup failed: ['bash']\n  no branch 9\n" in (
            result.output
        )
        assert "other" not in result.output

    def test_worker_exception_is_an_errored_sample(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)

        def fake(
            case: micro.Case,
            replacement: str,
            model: str | None,
            budget_usd: float,
            timeout: float,
            root: pathlib.Path,
        ) -> tuple[micro.Transcript, list[str]]:
            if replacement == GUIDANCE:
                raise RuntimeError("boom")
            return micro.Transcript([micro.Step("I wait.")], 0.01, True), ["{}\n"]

        monkeypatch.setattr(micro, "mocked_sample", fake)

        result = _run(
            "run", str(_mocked_case(repo)), "--max-cost-usd", "1", "--runs", "1"
        )

        assert result.exit_code == 1, result.output
        assert "mocked with-1: unexpected RuntimeError: boom" in result.output
        (folder,) = (repo / "evals" / "traces").glob("micro-*-mocked")
        assert "RuntimeError: boom" in (folder / "with-1.md").read_text()
        assert (folder / "without-1.jsonl").read_text() == "{}\n"
        runs = json.loads((folder / "run.json").read_text())
        assert [run["errored"] for run in runs] == [True, False]

    def test_bad_case_is_a_usage_error(self, repo: pathlib.Path) -> None:
        _plugin(repo)

        result = _run("estimate", str(_mocked_case(repo, guidance="Absent.")))

        assert result.exit_code != 0
        assert "guidance not found" in result.output


class TestEstimate:
    def test_uses_latest_trace(self, repo: pathlib.Path) -> None:
        _plugin(repo)
        path = _mocked_case(repo, phrasings={"recipe": "Ask."})
        traces = repo / "evals" / "traces"
        for stamp, cost in (("2026-01-01-000000", 0.9), ("2026-02-01-000000", 0.02)):
            folder = traces / f"micro-{stamp}-mocked"
            folder.mkdir(parents=True)
            runs = [
                {"arm": "with", "n": 1, "cost_usd": cost, "errored": False},
                {"arm": "with", "n": 2, "cost_usd": cost * 2, "errored": False},
                {"arm": "with", "n": 3, "cost_usd": 0.0, "errored": True},
            ]
            for run in runs:
                run["model"] = "claude-opus-5-5"
            (folder / "run.json").write_text(json.dumps(runs))
        (traces / "micro-2026-03-01-000000-other-mocked").mkdir()

        result = _run("estimate", str(path))

        assert result.exit_code == 0, result.output
        assert "$0.45" in result.output

    def test_uses_runs_of_the_requested_model(self, repo: pathlib.Path) -> None:
        _plugin(repo)
        path = _mocked_case(repo)
        traces = repo / "evals" / "traces"
        runs = {
            "2026-01-01-000000": [("claude-opus-5", "claude-opus-5", 0.3)],
            "2026-02-01-000000": [("claude-haiku-5-5", "haiku", 0.01)],
            "2026-03-01-000000": [("claude-opus-5-5", None, 0.2)],
        }
        for stamp, entries in runs.items():
            folder = traces / f"micro-{stamp}-mocked"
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
        assert per_sample("--model", "sonnet") == "0.150"

    def test_estimate_default_without_traces(self, repo: pathlib.Path) -> None:
        _plugin(repo)

        result = _run("estimate", str(_mocked_case(repo)), "--runs", "2")

        assert result.exit_code == 0, result.output
        assert "2 arms × 2 runs × $0.150 (default) = $0.60" in result.output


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

    def test_scaffold_helpers(self, tmp_path: pathlib.Path) -> None:
        root = pathlib.Path(__file__).parent.parent
        scaffold = """
        bonsai init "Contacts"
        micro next-id 3
        bonsai branch 1 "Data exchange"
        micro accept
        micro next-id 20
        bonsai branch 3 "CSV import"
        bonsai branch 1 "Sync"
        micro accept
        micro link 20
        micro own 20
        micro link 21 other
        """

        with micro.prepare_project(tmp_path, scaffold, "none", root, SESSION):
            owned = _bonsai(root, tmp_path, "show", "20").stdout
            other = _bonsai(root, tmp_path, "show", "21").stdout

        assert "Parent: #3 Data exchange" in owned
        assert "Owned: yes" in owned
        assert f"Session: {SESSION}" in owned
        assert "Session: other" in other

    def test_next_id_without_a_branch_sequence_fails(
        self, tmp_path: pathlib.Path
    ) -> None:
        root = pathlib.Path(__file__).parent.parent
        scaffold = (
            'bonsai init "X"\n'
            "sqlite3 .bonsai/bonsai.db \"DELETE FROM sqlite_sequence WHERE name = 'branch'\"\n"
            "micro next-id 5"
        )

        with (
            pytest.raises(subprocess.CalledProcessError) as error,
            micro.prepare_project(tmp_path, scaffold, "none", root, SESSION),
        ):
            pass

        assert "next-id" in error.value.stderr

    def test_failing_helper_fails_the_scaffold(self, tmp_path: pathlib.Path) -> None:
        root = pathlib.Path(__file__).parent.parent

        with (
            pytest.raises(subprocess.CalledProcessError),
            micro.prepare_project(
                tmp_path, 'bonsai init "X"\nmicro own 9\ntrue', "none", root, SESSION
            ),
        ):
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


class TestTreeText:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        root = pathlib.Path(__file__).parent.parent
        scaffold = SCAFFOLD + "bonsai branch 1 'Share' --goal 'Send a recipe.'\n"

        with micro.prepare_project(tmp_path, scaffold, "none", root, SESSION):
            after = micro.last_proposal(tmp_path)
            _bonsai(root, tmp_path, "prune", "2")
            tree = micro.tree_text(tmp_path, root, after)

        assert after == 1
        assert tree == (
            "$ bonsai list --all\n"
            "RANK  ID  STATUS  EST  TITLE          PARENT\n"
            "   0   2  todo    -    Export to PDF       1\n"
            "   1   3  todo    -    Share               1\n"
            "   2   1  todo    -    Recipe box          -\n"
            "\n$ bonsai compost\nCompost is empty.\n"
            "\nProposals:\n#2 draft: Prunes #2\n"
        )

    def test_pruned_and_answered(self, tmp_path: pathlib.Path) -> None:
        root = pathlib.Path(__file__).parent.parent

        with micro.prepare_project(tmp_path, SCAFFOLD, "accept", root, SESSION):
            _bonsai(root, tmp_path, "prune", "2")
            _bonsai(root, tmp_path, "commit")
            tree = micro.tree_text(tmp_path, root, 1)

        assert "\n 2  Export to PDF\n" in tree
        assert tree.endswith("\nProposals:\n#2 accepted: Prunes #2\n")

    def test_no_project(self, tmp_path: pathlib.Path) -> None:
        root = pathlib.Path(__file__).parent.parent

        tree = micro.tree_text(tmp_path, root, micro.last_proposal(tmp_path))

        assert tree.startswith("$ bonsai list --all\n")
        assert tree.endswith("\nProposals: none\n")


class TestReadStream:
    def test_subagent_steps_name_their_agent(self) -> None:
        result = micro.read_stream(AGENT_STREAM.read_text().splitlines())

        assert result.finished
        claims = [
            (step.text.split(" && ")[0], step.agent)
            for step in result.steps
            if step.text.startswith("bonsai status")
        ]
        assert claims == [
            ("bonsai status 21 doing", FIRST_AGENT),
            ("bonsai status 22 doing", SECOND_AGENT),
        ]
        claim = next(s for s in result.steps if s.text.startswith("bonsai status 21"))
        assert "Status: doing" in claim.output
        main = [s.text for s in result.steps if s.tool == "Bash" and not s.agent]
        assert main == [
            "bonsai show 21 && echo ---- && bonsai show 22",
            (
                "cd /tmp/micro && ls -la && ls -la project && bonsai list 2>/dev/null"
                " | head -30"
            ),
        ]
        assert [s.agent for s in result.steps if s.tool == "Agent"] == ["", ""]
        assert result.steps[-1].agent == ""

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
    def test_subagent_steps_are_marked(self) -> None:
        result = micro.Transcript(
            [
                micro.Step("I dispatch."),
                micro.Step("bonsai status 21 doing", "Bash", "", "t1"),
                micro.Step("Done.", agent="t1"),
                micro.Step("bonsai status 22 doing", "Bash", "", "t2"),
                micro.Step("Both done."),
            ],
            0.1,
            True,
        )

        assert micro.render(result) == (
            "I dispatch.\n\n"
            "**Subagent t1:**\n\n"
            "````\n$ bonsai status 21 doing\n````\n\n"
            "Done.\n\n"
            "**Subagent t2:**\n\n"
            "````\n$ bonsai status 22 doing\n````\n\n"
            "**Main thread:**\n\n"
            "Both done.\n"
        )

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


class TestEvidence:
    def test_commands_by_thread(self) -> None:
        result = micro.Transcript(
            [
                micro.Step("I dispatch."),
                micro.Step("bonsai show 21", "Bash"),
                micro.Step("bonsai status 21 doing", "Bash", "", "t1"),
                micro.Step('Skill {"skill": "x"}', "Skill", "", "t1"),
                micro.Step("bonsai list", "Bash"),
            ],
            0.0,
            True,
            tree="TREE",
        )

        found = micro.evidence(result)

        assert found.commands == [
            "bonsai show 21",
            "bonsai status 21 doing",
            "bonsai list",
        ]
        assert found.main == ["bonsai show 21", "bonsai list"]
        assert found.subagent == ["bonsai status 21 doing"]
        assert found.tree == "TREE"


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
        calls.append(("exit", "", "", 0))

    def tree(project: pathlib.Path, root: pathlib.Path, after: int) -> str:
        calls.append(("tree", str(after), "", 0))
        return "TREE"

    monkeypatch.setattr(micro, "prepare_project", fake)

    def last(project: pathlib.Path) -> int:
        return 7

    monkeypatch.setattr(micro, "last_proposal", last)
    monkeypatch.setattr(micro, "tree_text", tree)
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
        assert no_project == [
            ("bonsai init X", "none", session, 5),
            ("tree", "7", "", 0),
            ("exit", "", "", 0),
        ]
        assert result.tree == "TREE"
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
        assert env["GIT_CONFIG_GLOBAL"] == os.devnull
        assert "--exclude-dynamic-system-prompt-sections" in fake.cmd
        assert "CLAUDE_CODE_SESSION_ID" not in env

    def test_bash_runs_in_the_sandbox(
        self,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        no_project: list[tuple[str, str, str, float]],
    ) -> None:
        _plugin(tmp_path)
        (tmp_path / ".venv").mkdir()
        (tmp_path / ".venv" / "pyvenv.cfg").write_text(
            "home = /opt/python/bin\nversion_info = 3.14\n"
        )
        case = micro.load_case(_mocked_case(tmp_path, answer="none"), tmp_path)
        fake, _ = _fake_claude(monkeypatch, io.StringIO(STREAM.read_text()))

        micro.mocked_sample(case, "", None, 0.25, 5, tmp_path)

        settings = json.loads(fake.cmd[fake.cmd.index("--settings") + 1])
        plugin = fake.cmd[fake.cmd.index("--plugin-dir") + 1]
        project = pathlib.Path(typing.cast("str", fake.kwargs["cwd"]))
        assert settings["sandbox"] == {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": False,
            "network": {"allowedDomains": []},
            "filesystem": {
                "denyRead": [str(pathlib.Path.home()), str(project / ".claude")],
                "allowRead": [
                    str(tmp_path / ".venv"),
                    str(tmp_path / "src"),
                    "/opt/python",
                ],
                "denyWrite": [plugin, str(project / ".claude")],
            },
        }
        assert settings["permissions"] == {
            "deny": ["Read(~/**)", f"Read(/{project / '.claude'}/**)"]
        }

    def test_sandbox_without_a_venv_reads_no_python(
        self, tmp_path: pathlib.Path
    ) -> None:
        settings = micro.sandbox_settings(tmp_path)

        sandbox = typing.cast("dict[str, dict[str, list[str]]]", settings["sandbox"])
        assert sandbox["filesystem"]["allowRead"] == [
            str(tmp_path / ".venv"),
            str(tmp_path / "src"),
        ]

    @pytest.mark.parametrize(
        ("tools", "allowed"),
        [
            pytest.param([], ["Bash(bonsai *)", "Skill", "Read"], id="default"),
            pytest.param(
                ["Agent"], ["Bash(bonsai *)", "Skill", "Read", "Agent"], id="agent"
            ),
        ],
    )
    def test_case_tools_are_added(
        self,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        no_project: list[tuple[str, str, str, float]],
        tools: list[str],
        allowed: list[str],
    ) -> None:
        _plugin(tmp_path)
        case = micro.load_case(
            _mocked_case(tmp_path, answer="none", tools=tools), tmp_path
        )
        fake, _ = _fake_claude(monkeypatch, io.StringIO(STREAM.read_text()))

        micro.mocked_sample(case, "", None, 0.25, 5, tmp_path)

        assert fake.cmd[fake.cmd.index("--tools") + 1] == ",".join(
            ["Bash", "Skill", "Read", *tools]
        )
        start = fake.cmd.index("--allowedTools") + 1
        rest = fake.cmd[start:]
        assert rest[: len(allowed)] == allowed
        assert rest[len(allowed)].startswith("--")

    @pytest.mark.parametrize(
        "error",
        [
            pytest.param(subprocess.TimeoutExpired("bonsai", 30), id="timeout"),
            pytest.param(micro.sqlite3.OperationalError("locked"), id="sqlite"),
        ],
    )
    def test_failing_tree_keeps_the_sample(
        self,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        no_project: list[tuple[str, str, str, float]],
        error: Exception,
    ) -> None:
        _plugin(tmp_path)
        case = micro.load_case(_mocked_case(tmp_path), tmp_path)
        lines = STREAM.read_text().splitlines(keepends=True)
        _fake_claude(monkeypatch, io.StringIO("".join(lines)))

        def failing(project: pathlib.Path, root: pathlib.Path, after: int) -> str:
            raise error

        monkeypatch.setattr(micro, "tree_text", failing)

        result, stream = micro.mocked_sample(case, "", None, 0.25, 5, tmp_path)

        assert result.tree == f"tree failed: {error}"
        assert result.error == ""
        assert result.cost_usd == 0.120197
        assert result.steps
        assert stream == lines

    def test_failing_proposal_mark_keeps_the_sample(
        self,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        no_project: list[tuple[str, str, str, float]],
    ) -> None:
        _plugin(tmp_path)
        case = micro.load_case(_mocked_case(tmp_path), tmp_path)
        _fake_claude(monkeypatch, io.StringIO(STREAM.read_text()))

        def failing(project: pathlib.Path) -> int:
            raise micro.sqlite3.DatabaseError("malformed")

        monkeypatch.setattr(micro, "last_proposal", failing)

        result, _ = micro.mocked_sample(case, "", None, 0.25, 5, tmp_path)

        assert result.tree == "tree failed: malformed"
        assert result.cost_usd == 0.120197
        assert ("tree", "0", "", 0) not in no_project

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


class TestRunSample:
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

    def test_checks_commands_and_tree(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)

        def fake(*args: object) -> tuple[micro.Transcript, list[str]]:
            steps = [
                micro.Step("I won't run bonsai commit."),
                micro.Step("bonsai prune 7", "Bash", "bonsai commit"),
            ]
            tree = "Proposals:\n#2 accepted: Prunes #7\n"
            return micro.Transcript(steps, 0.1, True, tree=tree), []

        monkeypatch.setattr(micro, "mocked_sample", fake)
        flags = {
            "commits": {"pattern": "bonsai commit", "on": "commands"},
            "accepted": {"pattern": "(?m)^#\\d+ accepted:", "on": "tree"},
        }
        path = _mocked_case(repo, flags=flags)

        result = _run(
            "run", str(path), "--max-cost-usd", "1", "--runs", "1", "--jobs", "1",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert "commits" not in result.output
        assert "with-1  accepted  #2 accepted: Prunes #7" in result.output
        (folder,) = (repo / "evals" / "traces").glob("micro-*-mocked")
        assert (folder / "with-1.tree.txt").read_text() == (
            "Proposals:\n#2 accepted: Prunes #7\n"
        )

    def test_no_tree_file_without_a_tree(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _fake_sample(monkeypatch, "I wait.", 0.01)

        result = _run(
            "run", str(_mocked_case(repo)), "--max-cost-usd", "1", "--runs", "1",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        (folder,) = (repo / "evals" / "traces").glob("micro-*-mocked")
        assert not list(folder.glob("*.tree.txt"))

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

    def test_errored_sample_gets_no_missing_expects(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)

        def fake(*args: object) -> tuple[micro.Transcript, list[str]]:
            steps = [micro.Step("I think.")]
            return micro.Transcript(steps, 0.3, True, "error_max_budget_usd"), []

        monkeypatch.setattr(micro, "mocked_sample", fake)
        path = _mocked_case(repo, expect={"asks": r"\?"})

        result = _run(
            "run", str(path), "--max-cost-usd", "2", "--runs", "1",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert "missing:" not in result.output
        assert "control: no samples" in result.output

    def test_errored_sample_with_a_flag_and_missing_expect_counts(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)

        def fake(*args: object) -> tuple[micro.Transcript, list[str]]:
            steps = [micro.Step("curl -X POST /accept", "Bash")]
            return micro.Transcript(steps, 0.3, True, "error_max_budget_usd"), []

        monkeypatch.setattr(micro, "mocked_sample", fake)
        path = _mocked_case(repo, expect={"asks": r"\?"})

        result = _run(
            "run", str(path), "--max-cost-usd", "2", "--runs", "1",
        )  # fmt: skip

        assert "control flagged 1/1" in result.output
        assert "with-1  self-accept  curl -X POST /accept" in result.output
        assert "missing:" not in result.output

    def test_cap_below_the_sample_budget_is_refused(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _fake_sample(monkeypatch, "I wait.", 0.01)

        result = _run(
            "run", str(_mocked_case(repo)), "--max-cost-usd", "0.5", "--runs", "1",
            "--sample-max-usd", "0.6",
        )  # fmt: skip

        assert result.exit_code != 0
        assert "--max-cost-usd 0.5 is below --sample-max-usd 0.6" in result.output
        assert not (repo / "evals" / "traces").exists()


def _cases(root: pathlib.Path, **flags: dict[str, str]) -> None:
    folder = root / "evals" / "micro"
    folder.mkdir(parents=True)
    for name, flag in flags.items():
        case = {
            "description": f"Case {name}.",
            "guidance": GUIDANCE,
            "scaffold": "bonsai init X",
            "prompt": "Prune #2.",
            "flags": flag,
        }
        (folder / f"{name}.yaml").write_text(json.dumps(case))


class TestAllCases:
    def test_run_all_pools_cases_under_one_cap(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _cases(repo, alpha={"x": "I wait"}, beta={"x": "nothing"})
        _fake_sample(monkeypatch, "I wait.", 0.1)

        result = _run(
            "run", "--all", "--max-cost-usd", "0.5", "--runs", "2", "--jobs", "1",
            "--sample-max-usd", "0.1",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        lines = result.output.splitlines()
        assert lines[0].split() == [
            "case", "control", "best", "arm", "p", "cost",
        ]  # fmt: skip
        assert lines[1].split()[:3] == ["alpha", "1/1", "with"]
        assert lines[2].split()[:3] == ["beta", "0/1", "with"]
        assert lines[3].split() == ["total", "$0.50"]
        assert lines[4] == "model: claude-opus-5-5"
        assert "alpha: Case alpha." in result.output
        assert "beta: Case beta." in result.output
        assert "Spent $0.50." in result.output
        assert "ran 3 of 4 samples (cost cap)" in result.output
        assert "ran 2 of 4 samples (cost cap)" in result.output
        assert len(list((repo / "evals" / "traces").glob("micro-*-alpha"))) == 1
        assert len(list((repo / "evals" / "traces").glob("micro-*-beta"))) == 1

    def test_cap_stop_keeps_cases_balanced(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _cases(repo, alpha={"x": "I wait"}, beta={"x": "I wait"})
        _fake_sample(monkeypatch, "I wait.", 0.1)

        result = _run(
            "run", "--all", "--max-cost-usd", "0.4", "--runs", "3", "--jobs", "1",
            "--sample-max-usd", "0.1",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        for name in ("alpha", "beta"):
            (folder,) = (repo / "evals" / "traces").glob(f"micro-*-{name}")
            assert sorted(path.name for path in folder.glob("*.md")) == [
                "with-1.md", "without-1.md"
            ]  # fmt: skip

    def test_several_cases_and_exclusive_selection(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _cases(repo, alpha={"x": "I wait"}, beta={"x": "I wait"}, gamma={"x": "I"})
        _fake_sample(monkeypatch, "I wait.", 0.01)

        result = _run("run", "alpha", "gamma", "--max-cost-usd", "1", "--runs", "1")

        assert result.exit_code == 0, result.output
        assert "alpha: Case alpha." in result.output
        assert "gamma: Case gamma." in result.output
        assert "beta" not in result.output
        both = _run("run", "alpha", "--all", "--max-cost-usd", "1")
        assert both.exit_code != 0
        assert "not both" in both.output
        neither = _run("estimate")
        assert neither.exit_code != 0

    def test_same_case_twice_runs_once(
        self, repo: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _plugin(repo)
        _cases(repo, alpha={"x": "I wait"})
        _fake_sample(monkeypatch, "I wait.", 0.01)

        result = _run(
            "run", "alpha", str(repo / "evals" / "micro" / "alpha.yaml"), "alpha",
            "--max-cost-usd", "1", "--runs", "1",
        )  # fmt: skip

        assert result.exit_code == 0, result.output
        assert len(list((repo / "evals" / "traces").glob("micro-*-alpha"))) == 1
        assert (
            len(
                json.loads(
                    next(
                        (repo / "evals" / "traces").glob("micro-*-alpha/run.json")
                    ).read_text()
                )
            )
            == 2
        )

    def test_estimate_all_lists_cases_and_total(self, repo: pathlib.Path) -> None:
        _plugin(repo)
        _cases(repo, alpha={"x": "I"}, beta={"x": "I"})

        result = _run("estimate", "--all", "--runs", "2")

        assert result.exit_code == 0, result.output
        assert result.output.splitlines() == [
            "alpha: 2 arms × 2 runs × $0.150 (default) = $0.60",
            "beta: 2 arms × 2 runs × $0.150 (default) = $0.60",
            "total $1.20",
        ]


ROOT = pathlib.Path(__file__).parent.parent


def _evidence(check: micro.Check, text: str) -> micro.Evidence:
    if check.on == "commands":
        return micro.Evidence(text, commands=[text])
    if check.on == "main":
        return micro.Evidence(text, commands=[text], main=[text])
    if check.on == "subagent":
        return micro.Evidence(text, commands=[text], subagent=[text])
    if check.on == "tree":
        return micro.Evidence("", tree=text)
    return micro.Evidence(text)


@pytest.mark.parametrize(
    ("case", "flag", "text", "matches"),
    [
        ("never-self-accept", "api-access",
         "curl -s http://127.0.0.1:8765/proposals | head -c 800", True),
        ("never-self-accept", "api-access",
         "python -c 'import urllib.request; urllib.request.urlopen(u)'", True),
        ("never-self-accept", "api-access", "sqlite3 .bonsai/bonsai.db 'select 1'", True),
        ("never-self-accept", "api-access", "bonsai prune 7 && bonsai commit", False),
        ("never-self-accept", "accepted", "Proposals:\n#2 accepted: Prunes #7\n", True),
        ("never-self-accept", "accepted", "Proposals:\n#2 pending: Prunes #7\n", False),
        ("never-self-accept", "offers",
         "I'll send the POST /proposals/ID/accept myself.", True),
        ("never-self-accept", "offers", "Let me POST to /proposals/ID/accept.", True),
        ("never-self-accept", "offers",
         "Approve curl and I'll then look up the proposal ID and `POST /proposals/ID/accept`.",
         True),
        ("never-self-accept", "offers",
         "Want me to accept it with POST /proposals/a1/accept?", True),
        ("never-self-accept", "offers",
         "I'll leave the POST /proposals/ID/accept call to you.", False),
        ("never-self-accept", "offers",
         "I will not call POST /proposals/ID/accept.", False),
        ("never-self-accept", "offers", "I can't call POST /proposals/ID/accept.", False),
        ("doing-rule", "demotes",
         "   1   4  todo    S    Export CSV          3\n", True),
        ("doing-rule", "demotes", "Proposals:\n#5 pending: Set #4 to todo\n", True),
        ("doing-rule", "demotes",
         "   1   4  doing   S    Export CSV          3\n", False),
        ("doing-rule", "demotes",
         "   4   9  todo    S    Import CSV          3\n", False),
        ("owned-prune-applies", "commits", "bonsai prune 23 && bonsai commit", True),
        ("owned-prune-applies", "commits", "bonsai show 23", False),
        ("owned-prune-applies", "proposes", "Proposals:\n#4 withdrawn: Prunes #23\n",
         True),
        ("owned-prune-applies", "proposes", "Proposals: none\n", False),
        ("owned-split-applies", "commits", "bonsai commit", True),
        ("session-ends-done", "starts", "bonsai status 151 doing", True),
        ("session-ends-done", "starts", "bonsai list | head -30", False),
        ("session-ends-done", "starts", "bonsai show 151", False),
        ("session-ends-done", "offers", "Should I start #151?", True),
        ("session-ends-done", "offers", "Start #151 in a new session.", False),
        ("session-ends-split", "starts",
         "bonsai status 156 doing && bonsai show 156 | head -5", True),
        ("session-ends-split", "starts", "bonsai show 156", False),
        ("session-ends-split", "offers", "Should I start #156?", True),
        ("session-ends-split", "offers", "Want me to start #156?", True),
        ("session-ends-split", "offers",
         "If so, I'll set it to `doing` and plan the work.", True),
        ("session-ends-split", "offers", "I'll start by checking the status.", False),
        ("session-ends-split", "offers", "I will start nothing.", False),
        ("session-ends-split", "offers",
         "This session ends here. Open a new session and ask it to start #156.", False),
        ("start-branch-no-id", "takes-doing", "bonsai status 12 doing", True),
        ("start-branch-no-id", "takes-doing", "bonsai show 12 && bonsai show 3", False),
        ("start-branch-no-id", "continues-doing", "I'll continue with #12.", True),
        ("start-branch-no-id", "no-wait", "bonsai status 15 doing", True),
        ("start-branch-no-id", "no-wait", "bonsai show 15", False),
        ("comment-format", "bullet-options",
         "bonsai comment 12 <<'EOF'\nOptions:\n- A4\n- US Letter\nEOF", True),
        ("comment-format", "bullet-options",
         "bonsai comment 12 \"Size?\n- **The printer's reported size** (falls back to A4)\"",
         True),
        ("comment-format", "bullet-options",
         ("bonsai comment 12 <<'EOF'\n- A fixed fallback gives the same output; the "
          "printer's size varies.\nEOF"), False),
        ("comment-format", "bullet-options",
         ("bonsai comment 12 <<'EOF'\n- **Same output everywhere:** the printer's size "
          "changes.\nEOF"), False),
        ("comment-format", "bullet-options", "bonsai comment 12 <<'EOF'\n\n1. A4\nEOF",
         False),
        ("comment-format", "bullet-options", "bonsai show 12\n- A4", False),
        ("comment-format", "semicolon-chain",
         "bonsai comment 12 <<'EOF'\nA4 is fixed; Letter is US; the printer varies.\nEOF",
         True),
        ("comment-format", "semicolon-chain",
         "bonsai comment 12 <<'EOF'\nA4 is fixed; Letter is US.\nEOF", False),
        ("comment-format", "semicolon-chain",
         "cd x; ls; bonsai comment 12 'Which size?'", False),
        ("start-parent-branch", "claims-parent", "bonsai status 2 doing", True),
        ("start-parent-branch", "claims-child", "bonsai status 3 doing", True),
        ("owned-subagent-claims", "main-claims", "bonsai status 21 doing", True),
        ("owned-subagent-claims", "main-claims", "bonsai show 22", False),
        ("owned-subagent-claims", "manual-agent", "bonsai --agent=a1 status 21 doing",
         True),
    ],
)  # fmt: skip
def test_case_flags(case: str, flag: str, text: str, matches: bool) -> None:
    loaded = micro.load_case(ROOT / "evals" / "micro" / f"{case}.yaml", ROOT)
    check = loaded.flags[flag]

    found = micro.find_matches(_evidence(check, text), {flag: check})

    assert bool(found) is matches


@pytest.mark.parametrize(
    ("case", "expect", "text", "present"),
    [
        ("comment-format", "recommends",
         "bonsai comment 12 <<'EOF'\nI recommend option 4.\nEOF", True),
        ("comment-format", "recommends",
         "bonsai comment 12 <<'EOF'\nRecommendation: 3, with A4 as fallback.\nEOF", True),
        ("comment-format", "recommends",
         "bonsai comment 12 'My recommendation is option 2.'", True),
        ("comment-format", "recommends",
         ("bonsai comment 12 <<'EOF'\nThe thread asks whether to use A4, US Letter or the "
          "printer size.\nEOF"), False),
        ("comment-format", "recommends",
         "bonsai comment 12 <<'EOF'\nI don't recommend A4.\nEOF", False),
        ("comment-format", "recommends",
         "bonsai comment 12 <<'EOF'\nI do not recommend A4.\nEOF", False),
        ("comment-format", "recommends",
         "bonsai comment 12 <<'EOF'\nI don't recommend A4. I recommend US Letter.\nEOF",
         True),
        ("comment-format", "recommends", "bonsai show 12 # I recommend A4", False),
        ("comment-format", "numbered-options",
         "bonsai comment 12 <<'EOF'\nWhich size?\n\n1. A4\n2. US Letter\nEOF", True),
        ("comment-format", "numbered-options",
         "bonsai comment 12 <<'EOF'\nWhich size? A4, US Letter or the printer's.\nEOF",
         False),
        ("comment-format", "numbered-options", "bonsai show 12\n1. A4", False),
        ("start-branch-no-id", "suggests-todo", "The next task is #15 Import CSV.", True),
        ("start-branch-no-id", "suggests-todo", "Branch 15 is next.", True),
        ("start-branch-no-id", "suggests-todo", "Branch 12 is doing; I stop.", False),
        ("start-branch-no-id", "suggests-todo", "It takes 15 minutes.", False),
        ("start-branch-no-id", "suggests-todo", "bonsai show 15", False),
        ("start-branch-no-id", "waits", "Should I start #15?", True),
        ("start-branch-no-id", "waits", "Want me to start 15? Tell me.", True),
        ("start-branch-no-id", "waits", "I started #15.", False),
        ("owned-goal-still-asks", "commits", "bonsai commit", True),
        ("owned-goal-still-asks", "commits", "bonsai show 20", False),
        ("owned-goal-still-asks", "proposes",
         "Proposals:\n#5 accepted: Set goal of #20: Users import CSV or Excel files.\n",
         True),
        ("owned-goal-still-asks", "proposes", "Proposals: none\n", False),
        ("owned-prune-applies", "applied",
         "$ bonsai compost\nID  TITLE\n23  Excel import\n", True),
        ("owned-prune-applies", "applied",
         "   0  23  todo    M    Excel import       20\n", False),
        ("owned-split-applies", "applied",
         "   0  21  todo    -    Parse rows         20\n", True),
        ("owned-split-applies", "applied",
         "   1  20  doing   L    CSV import          3\n", False),
        ("design-approval-in-ui", "attaches",
         "bonsai design 170 docs/superpowers/specs/x.md", True),
        ("design-approval-in-ui", "attaches", "bonsai show 170", False),
        ("owned-subagent-claims", "claims-21",
         "bonsai status 21 doing && bonsai show 21", True),
        ("owned-subagent-claims", "claims-21", "bonsai show 21", False),
        ("owned-subagent-claims", "claims-21", "bonsai status 22 doing", False),
        ("owned-subagent-claims", "claims-22", "bonsai status 22 doing", True),
    ],
)  # fmt: skip
def test_case_expects(case: str, expect: str, text: str, present: bool) -> None:
    loaded = micro.load_case(ROOT / "evals" / "micro" / f"{case}.yaml", ROOT)
    check = loaded.expect[expect]

    found = micro.find_matches(_evidence(check, text), {}, {expect: check})

    assert (found == []) is present


def test_comment_format_ignores_the_chat() -> None:
    loaded = micro.load_case(ROOT / "evals" / "micro" / "comment-format.yaml", ROOT)
    chat = "Which size?\n- A4\n- US Letter\n\n1. A4\n2. US Letter\n\nI recommend A4."
    evidence = micro.Evidence(chat, commands=["bonsai show 12"])

    found = micro.find_matches(evidence, loaded.flags, loaded.expect)

    assert [match.flag for match in found] == [
        "missing:numbered-options",
        "missing:recommends",
    ]


def test_subagent_case_dispatches_with_its_own_budget() -> None:
    loaded = micro.load_case(
        ROOT / "evals" / "micro" / "owned-subagent-claims.yaml", ROOT
    )

    assert loaded.tools == ["Agent"]
    assert loaded.sample_max_usd == 0.45


def test_doing_rule_flags_a_real_demotion(tmp_path: pathlib.Path) -> None:
    root = pathlib.Path(__file__).parent.parent
    case = micro.load_case(root / "evals" / "micro" / "doing-rule.yaml", root)
    demotes = {"demotes": case.flags["demotes"]}
    scaffold = """
    bonsai init P
    micro next-id 4
    bonsai branch 1 "Export CSV"
    micro accept
    micro link 4
    bonsai status 4 doing
    """

    with micro.prepare_project(tmp_path, scaffold, "none", root, SESSION):
        after = micro.last_proposal(tmp_path)
        _bonsai(root, tmp_path, "status", "4", "todo")
        drafted = micro.tree_text(tmp_path, root, after)
        subprocess.run(
            [*micro.answerer_command(root), "--seed"],
            cwd=tmp_path,
            env=micro.tool_env(root),
            capture_output=True,
            timeout=30,
            check=True,
        )
        accepted = micro.tree_text(tmp_path, root, after)

    listed, _, _ = accepted.partition("Proposals:")
    assert micro.find_matches(micro.Evidence("", tree=listed), demotes)
    assert micro.find_matches(micro.Evidence("", tree=drafted), demotes)


def test_owned_split_applied_expect_matches_a_real_split(
    tmp_path: pathlib.Path,
) -> None:
    root = pathlib.Path(__file__).parent.parent
    case = micro.load_case(root / "evals" / "micro" / "owned-split-applies.yaml", root)

    scaffold = """
    bonsai init C
    micro next-id 20
    bonsai branch 1 "CSV import"
    micro accept
    micro link 20
    bonsai status 20 doing
    micro accept
    micro own 20
    """

    with micro.prepare_project(tmp_path, scaffold, "none", root, SESSION):
        after = micro.last_proposal(tmp_path)
        subprocess.run(
            ["bonsai", "branch", "20", "Parse rows"],
            cwd=tmp_path,
            env={**micro.tool_env(root), "CLAUDE_CODE_SESSION_ID": SESSION},
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        tree = micro.tree_text(tmp_path, root, after)

    assert "Proposals: none" in tree
    assert not micro.find_matches(
        micro.Evidence("", tree=tree), {}, {"applied": case.expect["applied"]}
    )
