import json
import os
import pathlib
import re
import subprocess

import click
import pytest
from conftest import make_project

import saikei
from saikei import cli, core, db, models, plugin

_SKILLS = {
    "using-bonsai",
    "start-branch",
    "split",
    "prioritise",
    "capture",
    "prune",
    "comment",
    "estimate",
}


def _skill_files() -> dict[str, str]:
    return {
        path.parent.name: path.read_text()
        for path in (plugin.PLUGIN_DIR / "skills").glob("*/SKILL.md")
    }


_SESSION_START = plugin.PLUGIN_DIR / "hooks" / "session-start.md"


def _frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert match is not None
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


class TestPackageData:
    def test_skill_names(self) -> None:
        skills = _skill_files()

        assert set(skills) == _SKILLS
        for name, text in skills.items():
            fields = _frontmatter(text)
            assert fields["name"] == name
            assert fields["description"]

    def test_plugin_version(self) -> None:
        manifest = json.loads(
            (plugin.PLUGIN_DIR / ".claude-plugin" / "plugin.json").read_text()
        )

        assert manifest["name"] == "bonsai"
        assert manifest["version"] == saikei.__version__

    def test_marketplace(self) -> None:
        marketplace = json.loads(
            (plugin.PLUGIN_DIR / ".claude-plugin" / "marketplace.json").read_text()
        )

        assert marketplace["name"] == "saikei"
        [entry] = marketplace["plugins"]
        assert entry["name"] == "bonsai"
        assert entry["source"] == "./"

    def test_hooks_registered(self) -> None:
        hooks = json.loads((plugin.PLUGIN_DIR / "hooks" / "hooks.json").read_text())[
            "hooks"
        ]

        for event, command in [
            ("UserPromptSubmit", "prompt-submit"),
            ("Stop", "stop"),
            ("SubagentStop", "subagent-stop"),
            ("PostToolUse", "progress"),
            ("PostToolUse", "tool-done"),
            ("PreToolUse", "pre-tool"),
        ]:
            matching = [
                hook
                for entry in hooks[event]
                for hook in entry["hooks"]
                if f"bonsai hook {command} " in hook["command"]
            ]
            assert len(matching) == 1
            assert command in cli.main.commands["hook"].commands  # type: ignore[attr-defined]

    def test_session_start_runs_on_resume(self) -> None:
        hooks = json.loads((plugin.PLUGIN_DIR / "hooks" / "hooks.json").read_text())
        [entry] = hooks["hooks"]["SessionStart"]

        assert entry["matcher"].split("|") == ["startup", "clear", "compact", "resume"]

    def test_progress_hook_is_async(self) -> None:
        # it runs after every tool call: it must never hold the agent up
        hooks = json.loads((plugin.PLUGIN_DIR / "hooks" / "hooks.json").read_text())
        [hook] = [
            hook
            for entry in hooks["hooks"]["PostToolUse"]
            for hook in entry["hooks"]
            if "bonsai hook progress " in hook["command"]
        ]
        assert hook["async"] is True

    def test_commands_exist(self) -> None:
        # commands are written in code (`bonsai list` or a code line)
        mentions = [
            match.groups()
            for text in [*_skill_files().values(), _SESSION_START.read_text()]
            for match in re.finditer(
                r"(?:^|`)bonsai ([a-z-]+)(?: ([a-z-]+))?", text, re.MULTILINE
            )
        ]

        assert mentions
        for command, sub in mentions:
            assert command in cli.main.commands, command
            group = cli.main.commands[command]
            if isinstance(group, click.Group):
                assert sub in group.commands, f"{command} {sub}"


def _make_project(root: pathlib.Path) -> pathlib.Path:
    database = root / ".bonsai" / "bonsai.db"
    database.parent.mkdir(parents=True)
    database.touch()
    return database


def _context(cwd: pathlib.Path, session_id: str | None = None) -> str:
    output = plugin.session_start_output(cwd, session_id)
    assert output is not None
    hook = json.loads(output)["hookSpecificOutput"]
    assert hook["hookEventName"] == "SessionStart"
    return hook["additionalContext"]


class TestSessionStartOutput:
    @pytest.mark.parametrize(
        "cwd", [pytest.param(".", id="project"), pytest.param("a/b", id="subfolder")]
    )
    def test_in_project(self, tmp_path: pathlib.Path, cwd: str) -> None:
        make_project(tmp_path)
        (tmp_path / cwd).mkdir(parents=True, exist_ok=True)

        context = _context(tmp_path / cwd)

        assert "the tree is the user's plan" in context.lower()
        assert "## Changes to the tree" in context
        assert "## Which skill to use" in context
        assert "bonsai:using-bonsai" in context
        assert "## Commands" not in context
        assert "## Concepts" not in context
        assert not context.startswith("---")
        assert "{focus}" not in context

    def test_skill_leaves_session_start_sections_out(self) -> None:
        # the hook already put them in context: the skill must not load them again
        skill = _skill_files()["using-bonsai"]

        assert "## Changes to the tree" not in skill
        assert "## Which skill to use" not in skill

    def test_plugin_dir_override(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        make_project(tmp_path)
        override = tmp_path / "copy"
        (override / "hooks").mkdir(parents=True)
        (override / "hooks" / "session-start.md").write_text(
            "Patched.\n\n{focus}\n\nEnd."
        )
        monkeypatch.setenv("SAIKEI_PLUGIN_DIR", str(override))

        context = _context(tmp_path)

        assert context == "Patched.\n\nEnd."

    def test_empty_plugin_dir_override_is_unset(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        make_project(tmp_path)
        monkeypatch.setenv("SAIKEI_PLUGIN_DIR", "")

        context = _context(tmp_path)

        assert "## Changes to the tree" in context

    def test_no_project(self, tmp_path: pathlib.Path) -> None:
        output = plugin.session_start_output(tmp_path, None)

        assert output is None

    def test_session_branch(self, tmp_path: pathlib.Path) -> None:
        database = make_project(tmp_path, (1, "A"), (2, "C"))
        engine = db.open_database(database)
        core.set_status(engine, 3, models.Status.DOING, session_id="s1")
        engine.dispose()

        assert "You work on #3 C\n" in _context(tmp_path, "s1")

    def test_no_session_branch(self, tmp_path: pathlib.Path) -> None:
        database = make_project(tmp_path, (1, "A"), (2, "C"))
        engine = db.open_database(database)
        core.set_status(engine, 3, models.Status.DOING, session_id="s1")
        engine.dispose()

        context = _context(tmp_path, "s2")

        assert "You work on" not in context
        assert "{focus}" not in context

    def test_unreadable_database(self, tmp_path: pathlib.Path) -> None:
        database = _make_project(tmp_path)
        database.write_text("not a database")

        context = _context(tmp_path)

        assert "## Changes to the tree" in context
        assert "You work on" not in context


class _FakeRun:
    def __init__(self, failing_step: int | None = None) -> None:
        self.calls: list[list[str]] = []
        self.failing_step = failing_step

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        code = 1 if len(self.calls) == self.failing_step else 0
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, code, stdout="boom", stderr="")


class TestInstall:
    def test_runs_steps_in_order(self) -> None:
        run = _FakeRun()

        plugin.install(run)

        assert run.calls == [
            ["claude", "plugin", "marketplace", "add", str(plugin.PLUGIN_DIR)],
            ["claude", "plugin", "install", "bonsai@saikei"],
        ]

    def test_step_fails(self) -> None:
        run = _FakeRun(failing_step=0)

        with pytest.raises(plugin.InstallError) as error:
            plugin.install(run)

        assert "claude plugin marketplace add" in str(error.value)
        assert "boom" in str(error.value)
        assert len(run.calls) == 1

    def test_claude_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def which(_: str) -> None:
            return None

        monkeypatch.setattr(plugin.shutil, "which", which)

        with pytest.raises(plugin.InstallError, match="claude"):
            plugin.install()


class TestHooksJson:
    def test_silent_without_bonsai_on_path(self, tmp_path: pathlib.Path) -> None:
        # bonsai installed in a venv that is not on the session's PATH
        hooks = json.loads((plugin.PLUGIN_DIR / "hooks" / "hooks.json").read_text())
        [entry] = hooks["hooks"]["SessionStart"]
        [command] = entry["hooks"]

        result = subprocess.run(
            ["/bin/sh", "-c", command["command"]],
            env={"PATH": str(tmp_path)},
            capture_output=True,
            text=True,
            check=False,
        )

        assert result.returncode == 0
        assert result.stdout == ""


# Estimated tokens (characters / 4): current size plus ~10% headroom. Raise one only on
# purpose: this text is in the agent's context in every session or every skill load.
_TOKEN_BUDGETS = {
    "session-start": 480,
    "using-bonsai": 745,
    "start-branch": 440,
    "split": 380,
    "prioritise": 260,
    "capture": 250,
    "prune": 295,
    "comment": 545,
    "estimate": 275,
}


def _tokens(text: str) -> int:
    return len(text) // 4


class TestTokenBudget:
    def test_every_skill_has_a_budget(self) -> None:
        assert set(_skill_files()) <= set(_TOKEN_BUDGETS)

    @pytest.mark.parametrize("name", sorted(_SKILLS))
    def test_skill(self, name: str) -> None:
        tokens = _tokens(_skill_files()[name])

        assert tokens <= _TOKEN_BUDGETS[name], (
            f"{name}/SKILL.md is ~{tokens} tokens, budget {_TOKEN_BUDGETS[name]}"
        )

    def test_session_start(self, tmp_path: pathlib.Path) -> None:
        database = make_project(tmp_path, (1, "A branch with a typical title length"))
        engine = db.open_database(database)
        core.set_status(engine, 2, models.Status.DOING)
        engine.dispose()

        tokens = _tokens(_context(tmp_path))

        assert tokens <= _TOKEN_BUDGETS["session-start"], (
            f"session-start context is ~{tokens} tokens, "
            f"budget {_TOKEN_BUDGETS['session-start']}"
        )


def _pre_tool_command() -> str:
    hooks = json.loads((plugin.PLUGIN_DIR / "hooks" / "hooks.json").read_text())
    [hook] = [
        hook
        for entry in hooks["hooks"]["PreToolUse"]
        for hook in entry["hooks"]
        if "bonsai hook pre-tool" in hook["command"]
    ]
    return hook["command"]


@pytest.mark.parametrize(
    ("payload", "runs"),
    [
        ({"tool_name": "Bash", "tool_input": {"command": "ls"}}, False),
        (
            {"tool_name": "Bash", "agent_id": "a", "tool_input": {"command": "ls"}},
            True,
        ),
    ],
)
def test_pre_tool_starts_bonsai_only_for_subagents(
    tmp_path: pathlib.Path, payload: dict[str, object], runs: bool
) -> None:
    marker = tmp_path / "ran"
    fake = tmp_path / "bonsai"
    fake.write_text(f"#!/bin/sh\ncat > {marker}\n")
    fake.chmod(0o755)

    subprocess.run(
        ["sh", "-c", _pre_tool_command()],
        input=json.dumps(payload),
        text=True,
        check=True,
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
    )

    assert marker.exists() is runs
    if runs:
        assert json.loads(marker.read_text()) == payload
