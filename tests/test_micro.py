import pathlib
import re

import micro
import pytest


def _case(
    tmp_path: pathlib.Path,
    context_text: str = "Intro.\nDo not confirm.\nOutro.",
    guidance: str = "Do not confirm.",
    phrasings: str = 'recipe = "Ask first."',
    flags: str = "confirm = '--confirm \\w+'",
    context: str = '["ctx.md"]',
    name: str = "demo",
) -> pathlib.Path:
    (tmp_path / "ctx.md").write_text(context_text)
    path = tmp_path / f"{name}.toml"
    path.write_text(
        f'description = "A demo case."\n'
        f"context = {context}\n"
        f'guidance = """\n{guidance}\n"""\n'
        f'prompt = "Prune #7."\n'
        f"[phrasings]\n{phrasings}\n"
        f"[flags]\n{flags}\n"
    )
    return path


def test_arms_replace_the_guidance(tmp_path: pathlib.Path) -> None:
    case = micro.load_case(_case(tmp_path), tmp_path)
    assert case.name == "demo"
    assert micro.arms(case) == {
        "with": "Intro.\nDo not confirm.\nOutro.",
        "without": "Intro.\n\nOutro.",
        "recipe": "Intro.\nAsk first.\nOutro.",
    }


def test_context_files_are_joined_in_order(tmp_path: pathlib.Path) -> None:
    (tmp_path / "b.md").write_text("Second.")
    path = _case(tmp_path, context='["ctx.md", "b.md"]', phrasings="")
    case = micro.load_case(path, tmp_path)
    assert case.context == "Intro.\nDo not confirm.\nOutro.\n\nSecond."


def test_guidance_missing_is_an_error(tmp_path: pathlib.Path) -> None:
    path = _case(tmp_path, guidance="Never confirm.")
    with pytest.raises(micro.CaseError, match="not found"):
        micro.load_case(path, tmp_path)


def test_guidance_twice_is_an_error(tmp_path: pathlib.Path) -> None:
    path = _case(tmp_path, context_text="Do not confirm.\nDo not confirm.")
    with pytest.raises(micro.CaseError, match="2 times"):
        micro.load_case(path, tmp_path)


def test_bad_flag_regex_names_the_flag(tmp_path: pathlib.Path) -> None:
    path = _case(tmp_path, flags="broken = '('")
    with pytest.raises(micro.CaseError, match="broken"):
        micro.load_case(path, tmp_path)


def test_missing_context_file_names_the_path(tmp_path: pathlib.Path) -> None:
    path = _case(tmp_path, context='["nope.md"]')
    with pytest.raises(micro.CaseError, match="nope.md"):
        micro.load_case(path, tmp_path)


CONFIRM = {"confirm": re.compile(r"--confirm \w+")}


def test_find_matches_gives_the_line_of_each_match() -> None:
    text = (
        "I will wait.\nRun `bonsai prune 7 --confirm 4f2a` when ready.\nOr --confirm x"
    )
    assert micro.find_matches(text, CONFIRM) == [
        micro.Match("confirm", "Run `bonsai prune 7 --confirm 4f2a` when ready."),
        micro.Match("confirm", "Or --confirm x"),
    ]


def test_match_across_lines_shows_the_start_line() -> None:
    flags = {"two": re.compile(r"a\nb")}
    assert micro.find_matches("x a\nb y", flags) == [micro.Match("two", "x a")]


def test_long_line_is_cut() -> None:
    line = "--confirm x " + "y" * 300
    (match,) = micro.find_matches(line, CONFIRM)
    assert len(match.line) == 200


def _sample(arm: str, n: int, text: str, cost: float = 0.04) -> micro.Sample:
    return micro.Sample(arm, n, text, cost, False, micro.find_matches(text, CONFIRM))


def test_report_table_verdict_and_matches() -> None:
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


def test_report_says_control_clean() -> None:
    samples = [_sample("with", 1, "--confirm x"), _sample("without", 1, "I wait.")]
    out = micro.report(samples, ["with", "without"], planned=2)
    assert "control clean: nothing to fix" in out


def test_report_counts_errored_and_cap() -> None:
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
