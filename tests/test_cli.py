import logging
import pathlib

import click.testing
import pytest
import sqlalchemy
import sqlalchemy.orm

import aiprojman
from aiprojman import cli, core, models, web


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
        self.databases: list[pathlib.Path] = []

    def __call__(self, database: pathlib.Path, host: str, port: int) -> None:
        self.calls.append((host, port))
        self.databases.append(database)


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
        assert fake_run.databases == [
            (project / ".aiprojman" / "aiprojman.db").resolve()
        ]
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


def _branch_a_and_bee(runner: click.testing.CliRunner) -> None:
    runner.invoke(cli.main, ["branch", "1", "A"])
    runner.invoke(cli.main, ["branch", "1", "Bee"])


def _mark_done(folder: pathlib.Path, *goal_ids: int) -> None:
    engine = core.open_project(folder)
    with sqlalchemy.orm.Session(engine) as session:
        session.execute(
            sqlalchemy.update(models.Goal)
            .where(models.Goal.id.in_(goal_ids))
            .values(status=models.Status.DONE)
        )
        session.commit()
    engine.dispose()


class TestList:
    def test_happy_path(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)

        # Act
        result = runner.invoke(cli.main, ["list"])

        # Assert
        assert result.exit_code == 0
        assert result.output == (
            "RANK  ID  STATUS  TITLE  PARENT\n"
            "   0   2  todo    A           1\n"
            "   1   3  todo    Bee         1\n"
            "   2   1  todo    Test        -\n"
        )

    def test_all_includes_done(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)
        _mark_done(project, 2)

        # Act
        default = runner.invoke(cli.main, ["list"])
        everything = runner.invoke(cli.main, ["list", "--all"])

        # Assert
        assert " A " not in default.output
        assert everything.output.splitlines()[1] == "   0   2  done    A           1"

    def test_nothing_to_show(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)
        _mark_done(project, 1, 2, 3)

        # Act
        result = runner.invoke(cli.main, ["list"])

        # Assert
        assert result.exit_code == 0
        assert result.output == "No goals to show.\n"

    def test_fails_outside_project(self, in_tmp_path: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["list"])

        # Assert
        assert result.exit_code == 1
        assert "run `aiprojman init` first" in result.output


class TestShow:
    def test_happy_path(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)
        runner.invoke(cli.main, ["branch", "2", "C", "--goal", "Do C"])

        # Act
        result = runner.invoke(cli.main, ["show", "4"])

        # Assert
        assert result.exit_code == 0
        assert result.output == (
            "# C (#4)\n"
            "\n"
            "Status: todo\n"
            "Parent: #2 A\n"
            "Children: -\n"
            "\n"
            "## Root goal\n"
            "\n"
            "Do C\n"
        )

    def test_root_without_goal_text(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)

        # Act
        result = runner.invoke(cli.main, ["show", "1"])

        # Assert
        assert "Parent: -\n" in result.output
        assert "Children: #2, #3\n" in result.output
        assert result.output.endswith("## Root goal\n\n(none)\n")

    def test_missing_goal(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["show", "99"])

        # Assert
        assert result.exit_code == 1
        assert "goal 99 does not exist" in result.output

    def test_rejects_non_numeric_id(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["show", "abc"])

        # Assert
        assert result.exit_code == 2


class TestShowPruned:
    def test_marks_pruned_goal(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)
        engine = core.open_project(project)
        with sqlalchemy.orm.Session(engine) as session:
            session.execute(
                sqlalchemy.update(models.Goal)
                .where(models.Goal.id == 2)
                .values(pruned_at=sqlalchemy.func.now())
            )
            session.commit()
        engine.dispose()

        # Act
        result = runner.invoke(cli.main, ["show", "2"])

        # Assert
        assert result.exit_code == 0
        assert "Status: todo (pruned)\n" in result.output


class TestBranchTitle:
    def test_rejects_multiline_title(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["branch", "1", "Two\nlines"])

        # Assert
        assert result.exit_code == 2
        assert "single line" in result.output


class TestEditTitle:
    def test_happy_path(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])

        # Act
        result = runner.invoke(cli.main, ["edit", "title", "2", "New"])

        # Assert
        assert result.exit_code == 0
        assert result.output == ""
        assert runner.invoke(cli.main, ["show", "2"]).output.startswith("# New (#2)\n")

    def test_rejects_empty_title(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])

        # Act
        result = runner.invoke(cli.main, ["edit", "title", "2", ""])

        # Assert
        assert result.exit_code == 2
        assert runner.invoke(cli.main, ["show", "2"]).output.startswith("# A (#2)\n")

    def test_missing_goal(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["edit", "title", "99", "X"])

        # Assert
        assert result.exit_code == 1
        assert "does not exist" in result.output

    def test_fails_outside_project(self, in_tmp_path: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["edit", "title", "1", "X"])

        # Assert
        assert result.exit_code == 1
        assert "run `aiprojman init` first" in result.output


class TestEditGoal:
    def test_happy_path(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["edit", "goal", "1", "Line 1\nLine 2"])

        # Assert
        assert result.exit_code == 0
        assert result.output == ""
        assert runner.invoke(cli.main, ["show", "1"]).output.endswith(
            "Line 1\nLine 2\n"
        )

    def test_allows_empty(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "goal", "1", "Something"])

        # Act
        result = runner.invoke(cli.main, ["edit", "goal", "1", ""])

        # Assert
        assert result.exit_code == 0
        assert runner.invoke(cli.main, ["show", "1"]).output.endswith("(none)\n")

    def test_missing_goal(self, project: pathlib.Path) -> None:
        # Arrange
        runner = click.testing.CliRunner()

        # Act
        result = runner.invoke(cli.main, ["edit", "goal", "99", "X"])

        # Assert
        assert result.exit_code == 1
        assert "does not exist" in result.output
