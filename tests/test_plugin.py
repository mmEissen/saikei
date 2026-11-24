import json
import pathlib
import re
import subprocess

import click
import pytest

import saikei
from saikei import cli, plugin

_SKILLS = {"using-bonsai", "next-task", "split", "prioritise", "capture", "prune"}


def _skill_files() -> dict[str, str]:
    return {
        path.parent.name: path.read_text()
        for path in (plugin.PLUGIN_DIR / "skills").glob("*/SKILL.md")
    }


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
        # Arrange / Act
        skills = _skill_files()

        # Assert
        assert set(skills) == _SKILLS
        for name, text in skills.items():
            fields = _frontmatter(text)
            assert fields["name"] == name
            assert fields["description"]

    def test_plugin_version(self) -> None:
        # Arrange / Act
        manifest = json.loads(
            (plugin.PLUGIN_DIR / ".claude-plugin" / "plugin.json").read_text()
        )

        # Assert
        assert manifest["name"] == "bonsai"
        assert manifest["version"] == saikei.__version__

    def test_marketplace(self) -> None:
        # Arrange / Act
        marketplace = json.loads(
            (plugin.PLUGIN_DIR / ".claude-plugin" / "marketplace.json").read_text()
        )

        # Assert
        assert marketplace["name"] == "saikei"
        [entry] = marketplace["plugins"]
        assert entry["name"] == "bonsai"
        assert entry["source"] == "./"

    def test_commands_exist(self) -> None:
        # Arrange: commands are written in code (`bonsai list` or a code line)
        mentions = [
            match.groups()
            for text in _skill_files().values()
            for match in re.finditer(
                r"(?:^|`)bonsai ([a-z-]+)(?: ([a-z-]+))?", text, re.MULTILINE
            )
        ]

        # Act / Assert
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


class TestSessionStartOutput:
    @pytest.mark.parametrize(
        "cwd", [pytest.param(".", id="project"), pytest.param("a/b", id="subfolder")]
    )
    def test_in_project(self, tmp_path: pathlib.Path, cwd: str) -> None:
        # Arrange
        _make_project(tmp_path)
        (tmp_path / cwd).mkdir(parents=True, exist_ok=True)

        # Act
        output = plugin.session_start_output(tmp_path / cwd)

        # Assert
        assert output is not None
        hook = json.loads(output)["hookSpecificOutput"]
        assert hook["hookEventName"] == "SessionStart"
        assert "bonsai list" in hook["additionalContext"]
        assert not hook["additionalContext"].startswith("---")

    def test_no_project(self, tmp_path: pathlib.Path) -> None:
        # Act
        output = plugin.session_start_output(tmp_path)

        # Assert
        assert output is None

    def test_does_not_touch_database(self, tmp_path: pathlib.Path) -> None:
        # Arrange: an empty file is not a valid database, opening it would migrate it
        database = _make_project(tmp_path)

        # Act
        output = plugin.session_start_output(tmp_path)

        # Assert
        assert output is not None
        assert database.stat().st_size == 0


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
        # Arrange
        run = _FakeRun()

        # Act
        plugin.install(run)

        # Assert
        assert run.calls == [
            ["claude", "plugin", "marketplace", "add", str(plugin.PLUGIN_DIR)],
            ["claude", "plugin", "install", "bonsai@saikei"],
        ]

    def test_step_fails(self) -> None:
        # Arrange
        run = _FakeRun(failing_step=0)

        # Act
        with pytest.raises(plugin.InstallError) as error:
            plugin.install(run)

        # Assert
        assert "claude plugin marketplace add" in str(error.value)
        assert "boom" in str(error.value)
        assert len(run.calls) == 1

    def test_claude_missing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Arrange
        def which(_: str) -> None:
            return None

        monkeypatch.setattr(plugin.shutil, "which", which)

        # Act / Assert
        with pytest.raises(plugin.InstallError, match="claude"):
            plugin.install()


class TestHooksJson:
    def test_silent_without_bonsai_on_path(self, tmp_path: pathlib.Path) -> None:
        # Arrange: bonsai installed in a venv that is not on the session's PATH
        hooks = json.loads((plugin.PLUGIN_DIR / "hooks" / "hooks.json").read_text())
        [entry] = hooks["hooks"]["SessionStart"]
        [command] = entry["hooks"]

        # Act
        result = subprocess.run(
            ["/bin/sh", "-c", command["command"]],
            env={"PATH": str(tmp_path)},
            capture_output=True,
            text=True,
            check=False,
        )

        # Assert
        assert result.returncode == 0
        assert result.stdout == ""
