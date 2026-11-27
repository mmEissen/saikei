import pathlib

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
