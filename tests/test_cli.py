import logging
import pathlib

import click.testing
import pytest

import aiprojman
from aiprojman import cli, core, web


class TestVersion:
    def test_happy_path(self) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["version"])

        # Assert
        assert result.exit_code == 0
        assert result.output == f"{aiprojman.__version__}\n"


class _FakeRun:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def __call__(self, host: str, port: int) -> None:
        self.calls.append((host, port))


@pytest.fixture
def fake_run(monkeypatch: pytest.MonkeyPatch) -> _FakeRun:
    fake = _FakeRun()
    monkeypatch.setattr(web, "run", fake)
    return fake


@pytest.fixture
def in_tmp_path(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> pathlib.Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def project(in_tmp_path: pathlib.Path) -> pathlib.Path:
    core.init_project(in_tmp_path, "Test")
    return in_tmp_path


class TestUi:
    def test_happy_path(
        self,
        project: pathlib.Path,
        fake_run: _FakeRun,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # Arrange
        caplog.set_level(logging.INFO)
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["ui"])

        # Assert
        assert result.exit_code == 0
        assert fake_run.calls == [("127.0.0.1", 8765)]
        assert "http://127.0.0.1:8765" in caplog.text

    def test_custom_host_and_port(
        self, project: pathlib.Path, fake_run: _FakeRun
    ) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(
            cli.main, ["ui", "--host", "localhost", "--port", "8123"]
        )

        # Assert
        assert result.exit_code == 0
        assert fake_run.calls == [("localhost", 8123)]

    @pytest.mark.parametrize(
        "port",
        [pytest.param("0", id="zero"), pytest.param("70000", id="above_max")],
    )
    def test_rejects_invalid_port(
        self, project: pathlib.Path, fake_run: _FakeRun, port: str
    ) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["ui", "--port", port])

        # Assert
        assert result.exit_code == 2
        assert fake_run.calls == []

    def test_warns_when_reachable_from_network(
        self,
        project: pathlib.Path,
        fake_run: _FakeRun,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["ui", "--host", "0.0.0.0"])

        # Assert
        assert result.exit_code == 0
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert any("no authentication" in r.getMessage() for r in warnings)

    def test_no_warning_for_local_host(
        self,
        project: pathlib.Path,
        fake_run: _FakeRun,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["ui", "--host", "localhost"])

        # Assert
        assert result.exit_code == 0
        assert not [r for r in caplog.records if r.levelno == logging.WARNING]

    def test_fails_outside_project(
        self, in_tmp_path: pathlib.Path, fake_run: _FakeRun
    ) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["ui"])

        # Assert
        assert result.exit_code == 1
        assert "run `aiprojman init` first" in result.output
        assert fake_run.calls == []


class TestInit:
    def test_happy_path(self, in_tmp_path: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(
            cli.main, ["init", "AiProjMan", "--goal", "Build a tool"]
        )

        # Assert
        assert result.exit_code == 0
        assert ".aiprojman/aiprojman.db" in result.output
        assert (in_tmp_path / ".aiprojman" / "aiprojman.db").is_file()

    def test_refuses_existing_project(self, in_tmp_path: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["init", "First"])

        # Act
        result = runner.invoke(cli.main, ["init", "Second"])

        # Assert
        assert result.exit_code == 1
        assert "already exists" in result.output

    @pytest.mark.parametrize(
        "title", [pytest.param("", id="empty"), pytest.param("   ", id="blank")]
    )
    def test_rejects_empty_title(self, in_tmp_path: pathlib.Path, title: str) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["init", title])

        # Assert
        assert result.exit_code == 2
        assert not (in_tmp_path / ".aiprojman").exists()

    def test_hides_migration_logs(
        self, in_tmp_path: pathlib.Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Arrange
        caplog.set_level(logging.INFO)
        runner = click.testing.CliRunner()

        # Act
        runner.invoke(cli.main, ["init", "Project"])

        # Assert
        assert not [r for r in caplog.records if r.name.startswith("alembic")]


class TestBranch:
    def test_happy_path(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["branch", "1", "Child", "--goal", "Do it"])

        # Assert
        assert result.exit_code == 0
        assert result.output == "2\n"

    def test_refuses_missing_parent(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["branch", "99", "X"])

        # Assert
        assert result.exit_code == 1
        assert "does not exist" in result.output

    def test_rejects_empty_title(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["branch", "1", ""])

        # Assert
        assert result.exit_code == 2
        assert "must not be empty" in result.output

    def test_rejects_non_numeric_parent(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["branch", "abc", "X"])

        # Assert
        assert result.exit_code == 2

    def test_fails_outside_project(self, in_tmp_path: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["branch", "1", "X"])

        # Assert
        assert result.exit_code == 1
        assert "run `aiprojman init` first" in result.output
