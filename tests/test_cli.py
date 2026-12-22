import datetime
import json
import logging
import os
import pathlib
import subprocess
import sys
import typing

import click.testing
import pytest
import sqlalchemy
import sqlalchemy.orm
from conftest import answering, make_project, wait_for

import saikei
from saikei import (
    cli,
    core,
    db,
    history,
    models,
    ownership,
    plugin,
    proposals,
    upgrade,
    web,
)


class TestVersion:
    def test_happy_path(self) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["version"])

        assert result.exit_code == 0
        assert result.output == f"{saikei.__version__}\n"


class _FakeServer:
    def __init__(self, port: int) -> None:
        self.port = port
        self.served = False

    def serve_forever(self) -> None:
        self.served = True


class _FakeRun:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int | None]] = []
        self.databases: list[pathlib.Path] = []
        self.servers: list[_FakeServer] = []
        self.taken: set[int] = set()

    def __call__(
        self, database: pathlib.Path, host: str, port: int | None
    ) -> _FakeServer:
        self.calls.append((host, port))
        self.databases.append(database)
        if port in self.taken:
            raise web.PortInUseError(port)
        server = _FakeServer(9999 if port is None else port)
        self.servers.append(server)
        return server


@pytest.fixture
def fake_run(monkeypatch: pytest.MonkeyPatch) -> _FakeRun:
    fake = _FakeRun()
    monkeypatch.setattr(web, "bind", fake)
    monkeypatch.setattr(cli, "is_dev_install", lambda: False)
    return fake


@pytest.fixture
def in_tmp_path(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> pathlib.Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def accept_drafts(monkeypatch: pytest.MonkeyPatch) -> None:
    """After each command run by a ``CliRunner``, commit any draft proposal and accept it
    as the user: the tests see the change applied, as the user's click would."""
    invoke = click.testing.CliRunner.invoke

    def invoke_and_accept(
        self: click.testing.CliRunner, *args: typing.Any, **kwargs: typing.Any
    ) -> click.testing.Result:
        result = invoke(self, *args, **kwargs)
        try:
            database = db.find_database(pathlib.Path.cwd())
        except db.ProjectNotFoundError:
            return result
        engine = db.open_database(database)
        user = db.open_database(database, actor=models.Actor.USER)
        try:
            proposal_id = proposals.commit(engine)
        except proposals.NoDraftError:
            pass
        else:
            proposals.accept(user, proposal_id)
        finally:
            engine.dispose()
            user.dispose()
        return result

    monkeypatch.setattr(click.testing.CliRunner, "invoke", invoke_and_accept)


@pytest.fixture
def project(in_tmp_path: pathlib.Path, accept_drafts: None) -> pathlib.Path:
    """Root (1) only; drafts are committed and accepted after each command."""
    make_project(in_tmp_path)
    return in_tmp_path


class TestUi:
    def test_happy_path(
        self,
        project: pathlib.Path,
        fake_run: _FakeRun,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.INFO)
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["ui"])

        assert result.exit_code == 0
        assert fake_run.calls == [("127.0.0.1", None)]
        assert fake_run.databases == [(project / ".bonsai" / "bonsai.db").resolve()]
        assert result.output == "http://127.0.0.1:9999\n"
        assert "http://127.0.0.1:9999" in caplog.text
        assert fake_run.servers[0].served

    def test_dev_install_reloads(
        self,
        project: pathlib.Path,
        fake_run: _FakeRun,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(cli, "is_dev_install", lambda: True)
        served: list[tuple[object, bool]] = []

        def serve(server: object, *, reload: bool) -> None:
            served.append((server, reload))

        monkeypatch.setattr(web, "serve", serve)

        result = click.testing.CliRunner().invoke(cli.main, ["ui"])

        assert result.exit_code == 0
        assert served == [(fake_run.servers[0], True)]

    def test_ipv6_url(self, project: pathlib.Path, fake_run: _FakeRun) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["ui", "--host", "::1"])

        assert result.output == "http://[::1]:9999\n"

    def test_port_in_use(self, project: pathlib.Path, fake_run: _FakeRun) -> None:
        fake_run.taken.add(8123)

        result = click.testing.CliRunner().invoke(cli.main, ["ui", "--port", "8123"])

        assert result.exit_code == 1
        assert "port 8123 is in use" in result.output

    def test_custom_host_and_port(
        self, project: pathlib.Path, fake_run: _FakeRun
    ) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(
            cli.main, ["ui", "--host", "localhost", "--port", "8123"]
        )

        assert result.exit_code == 0
        assert fake_run.calls == [("localhost", 8123)]
        assert result.output == "http://localhost:8123\n"

    @pytest.mark.parametrize(
        "port",
        [pytest.param("0", id="zero"), pytest.param("70000", id="above_max")],
    )
    def test_rejects_invalid_port(
        self, project: pathlib.Path, fake_run: _FakeRun, port: str
    ) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["ui", "--port", port])

        assert result.exit_code == 2
        assert fake_run.calls == []

    def test_warns_when_reachable_from_network(
        self,
        project: pathlib.Path,
        fake_run: _FakeRun,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["ui", "--host", "0.0.0.0"])

        assert result.exit_code == 0
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert any("no authentication" in r.getMessage() for r in warnings)

    def test_no_warning_for_local_host(
        self,
        project: pathlib.Path,
        fake_run: _FakeRun,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["ui", "--host", "localhost"])

        assert result.exit_code == 0
        assert not [r for r in caplog.records if r.levelno == logging.WARNING]

    def test_fails_outside_project(
        self, in_tmp_path: pathlib.Path, fake_run: _FakeRun
    ) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["ui"])

        assert result.exit_code == 1
        assert "run `bonsai init` first" in result.output
        assert fake_run.calls == []


class TestInit:
    def test_happy_path(self, in_tmp_path: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(
            cli.main, ["init", "AiProjMan", "--goal", "Build a tool"]
        )

        assert result.exit_code == 0
        assert ".bonsai/bonsai.db" in result.output
        assert (in_tmp_path / ".bonsai" / "bonsai.db").is_file()

    def test_refuses_existing_project(self, in_tmp_path: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["init", "First"])

        result = runner.invoke(cli.main, ["init", "Second"])

        assert result.exit_code == 1
        assert "already exists" in result.output

    @pytest.mark.parametrize(
        "title", [pytest.param("", id="empty"), pytest.param("   ", id="blank")]
    )
    def test_rejects_empty_title(self, in_tmp_path: pathlib.Path, title: str) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["init", title])

        assert result.exit_code == 2
        assert not (in_tmp_path / ".bonsai").exists()

    def test_hides_migration_logs(
        self, in_tmp_path: pathlib.Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.INFO)
        runner = click.testing.CliRunner()

        runner.invoke(cli.main, ["init", "Project"])

        assert not [r for r in caplog.records if r.name.startswith("alembic")]


class TestBranch:
    def test_happy_path(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["branch", "1", "Child", "--goal", "Do it"])

        assert result.exit_code == 0
        assert result.stdout == "2\n"

    def test_refuses_missing_parent(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["branch", "99", "X"])

        assert result.exit_code == 1
        assert "does not exist" in result.output

    @pytest.mark.parametrize(
        ("title", "message"),
        [("", "must not be empty"), ("Two\nlines", "single line")],
    )
    def test_rejects_invalid_title(
        self, project: pathlib.Path, title: str, message: str
    ) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["branch", "1", title])

        assert result.exit_code == 2
        assert message in result.output

    def test_rejects_non_numeric_parent(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["branch", "abc", "X"])

        assert result.exit_code == 2

    def test_fails_outside_project(self, in_tmp_path: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["branch", "1", "X"])

        assert result.exit_code == 1
        assert "run `bonsai init` first" in result.output


def _branch_a_and_bee(runner: click.testing.CliRunner) -> None:
    runner.invoke(cli.main, ["branch", "1", "A"])
    runner.invoke(cli.main, ["branch", "1", "Bee"])


def _mark_done(folder: pathlib.Path, *branch_ids: int) -> None:
    engine = core.open_project(folder)
    with sqlalchemy.orm.Session(engine) as session:
        session.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id.in_(branch_ids))
            .values(status=models.Status.DONE)
        )
        session.commit()
    engine.dispose()


class TestList:
    def test_happy_path(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)

        result = runner.invoke(cli.main, ["list"])

        assert result.exit_code == 0
        assert result.output == (
            "RANK  ID  STATUS  EST  TITLE  PARENT\n"
            "   0   2  todo    -    A           1\n"
            "   1   3  todo    -    Bee         1\n"
            "   2   1  todo    -    Root        -\n"
        )

    def test_all_includes_done(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)
        _mark_done(project, 2)

        default = runner.invoke(cli.main, ["list"])
        everything = runner.invoke(cli.main, ["list", "--all"])

        assert " A " not in default.output
        assert (
            everything.output.splitlines()[1] == "   0   2  done    -    A           1"
        )

    def test_nothing_to_show(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)
        _mark_done(project, 1, 2, 3)

        result = runner.invoke(cli.main, ["list"])

        assert result.exit_code == 0
        assert result.output == "No branches to show.\n"


class TestShow:
    def test_happy_path(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)
        runner.invoke(cli.main, ["branch", "2", "C", "--goal", "Do C"])

        result = runner.invoke(cli.main, ["show", "4"])

        assert result.exit_code == 0
        assert result.output == (
            "# C (#4)\n\nStatus: todo\nEstimate: -\nWorked: -\nParent: #2 A\nChildren: -\n\n## Goal\n\nDo C\n"
        )

    def test_root_without_goal_text(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)

        result = runner.invoke(cli.main, ["show", "1"])

        assert "Parent: -\n" in result.output
        assert "Children: #2, #3\n" in result.output
        assert result.output.endswith("## Goal\n\n(none)\n")

    def test_worked_line(self, project: pathlib.Path) -> None:
        engine = core.open_project(project)
        started = datetime.datetime(2026, 1, 1, 12, 0)
        with engine.begin() as connection:
            connection.execute(
                sqlalchemy.insert(models.WorkSpan).values(
                    branch_id=1,
                    session_id="s",
                    confirmed=True,
                    started_at=started,
                    ended_at=started + datetime.timedelta(minutes=65),
                    output_tokens=1_400_000,
                )
            )
        engine.dispose()

        result = click.testing.CliRunner().invoke(cli.main, ["show", "1"])

        assert "Estimate: -\nWorked: 1h 5m · 1.4M tokens\nParent: -\n" in result.output

    def test_worked_line_with_cost(self, project: pathlib.Path) -> None:
        engine = core.open_project(project)
        started = datetime.datetime(2026, 1, 1, 12, 0)
        with engine.begin() as connection:
            connection.execute(
                sqlalchemy.insert(models.WorkSpan).values(
                    branch_id=1,
                    session_id="s",
                    confirmed=True,
                    started_at=started,
                    ended_at=started + datetime.timedelta(minutes=13),
                    output_tokens=31_000,
                    cost=1.24,
                )
            )
        engine.dispose()

        result = click.testing.CliRunner().invoke(cli.main, ["show", "1"])

        assert "Worked: 13m · 31k tokens · $1.24\n" in result.output

    def test_omits_empty_details(self, project: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["show", "1"])

        assert "## Details" not in result.output

    def test_missing_goal(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["show", "99"])

        assert result.exit_code == 1
        assert "branch 99 does not exist" in result.output

    def test_rejects_non_numeric_id(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["show", "abc"])

        assert result.exit_code == 2


def _prune_directly(project: pathlib.Path, branch_id: int) -> None:
    engine = core.open_project(project)
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id == branch_id)
            .values(pruned_at=datetime.datetime(2026, 11, 25))
        )
    engine.dispose()


_STDIN_TEXT = "Q?\n\n1. `a`: $x\n"


class TestComment:
    def test_prints_thread_id(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["comment", "1", "Q?"])

        assert result.exit_code == 0
        engine = core.open_project(project)
        [thread] = core.get_branch(engine, 1).threads
        engine.dispose()
        assert result.output == f"{thread.id}\n"
        assert [c.text for c in thread.comments] == ["Q?"]

    @pytest.mark.parametrize("dash", [["-"], []])
    def test_reads_stdin(self, project: pathlib.Path, dash: list[str]) -> None:
        result = click.testing.CliRunner().invoke(
            cli.main, ["comment", "1", *dash], input=_STDIN_TEXT
        )

        assert result.exit_code == 0
        engine = core.open_project(project)
        [thread] = core.get_branch(engine, 1).threads
        engine.dispose()
        assert [c.text for c in thread.comments] == [_STDIN_TEXT.rstrip("\n")]

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            (["99", "Q?"], "branch 99 does not exist"),
            (["1", " "], "comment is empty"),
        ],
    )
    def test_errors(self, project: pathlib.Path, args: list[str], message: str) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["comment", *args])

        assert result.exit_code == 1
        assert message in result.output

    def test_pruned(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])
        _prune_directly(project, 2)

        result = runner.invoke(cli.main, ["comment", "2", "Q?"])

        assert result.exit_code == 1
        assert "branch 2 is pruned" in result.output


class TestReply:
    def test_adds_comment(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        thread_id = runner.invoke(cli.main, ["comment", "1", "Q?"]).output.strip()

        result = runner.invoke(cli.main, ["reply", thread_id, "more"])

        assert result.exit_code == 0
        assert result.output == ""
        engine = core.open_project(project)
        [thread] = core.get_branch(engine, 1).threads
        engine.dispose()
        assert [c.text for c in thread.comments] == ["Q?", "more"]

    @pytest.mark.parametrize("dash", [["-"], []])
    def test_reads_stdin(self, project: pathlib.Path, dash: list[str]) -> None:
        runner = click.testing.CliRunner()
        thread_id = runner.invoke(cli.main, ["comment", "1", "Q?"]).output.strip()

        result = runner.invoke(cli.main, ["reply", thread_id, *dash], input=_STDIN_TEXT)

        assert result.exit_code == 0
        engine = core.open_project(project)
        [thread] = core.get_branch(engine, 1).threads
        engine.dispose()
        assert [c.text for c in thread.comments] == ["Q?", _STDIN_TEXT.rstrip("\n")]

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            (["99", "R"], "thread 99 does not exist"),
            (["1", ""], "comment is empty"),
        ],
    )
    def test_errors(self, project: pathlib.Path, args: list[str], message: str) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["comment", "1", "Q?"])

        result = runner.invoke(cli.main, ["reply", *args])

        assert result.exit_code == 1
        assert message in result.output

    def test_pruned(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])
        thread_id = runner.invoke(cli.main, ["comment", "2", "Q?"]).output.strip()
        _prune_directly(project, 2)

        result = runner.invoke(cli.main, ["reply", thread_id, "R"])

        assert result.exit_code == 1
        assert "branch 2 is pruned" in result.output


def _user_reply(project: pathlib.Path, thread_id: int, text: str) -> None:
    engine = core.open_project(project).execution_options(
        **history.actor_option(models.Actor.USER)
    )
    core.reply(engine, thread_id, text)
    engine.dispose()


def _awaiting_pid(project: pathlib.Path, thread_id: int) -> int | None:
    engine = core.open_project(project)
    with sqlalchemy.orm.Session(engine) as session:
        thread = session.get(models.Thread, thread_id)
        assert thread is not None
        pid = thread.awaiting_pid
    engine.dispose()
    return pid


class TestAwait:
    def test_prints_existing_reply(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        thread_id = int(runner.invoke(cli.main, ["comment", "1", "Q?"]).output)
        _user_reply(project, thread_id, "A!")

        result = runner.invoke(cli.main, ["await", str(thread_id)])

        assert result.exit_code == 0
        assert result.output == "A!\n"

    def test_prints_several_replies(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        thread_id = int(runner.invoke(cli.main, ["comment", "1", "Q?"]).output)
        _user_reply(project, thread_id, "a")
        _user_reply(project, thread_id, "b")

        result = runner.invoke(cli.main, ["await", str(thread_id)])

        assert result.exit_code == 0
        assert result.output == "a\n\nb\n"

    def test_missing_thread(self, project: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["await", "99"])

        assert result.exit_code == 1
        assert "thread 99 does not exist" in result.output

    def test_pruned(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])
        thread_id = runner.invoke(cli.main, ["comment", "2", "Q?"]).output.strip()
        _prune_directly(project, 2)

        result = runner.invoke(cli.main, ["await", thread_id])

        assert result.exit_code == 1
        assert "branch 2 is pruned" in result.output

    def test_sigterm_clears_pid(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        thread_id = int(runner.invoke(cli.main, ["comment", "1", "Q?"]).output)
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "from saikei import cli; cli.main()",
                "await",
                str(thread_id),
            ],
            cwd=project,
        )
        try:
            assert wait_for(lambda: _awaiting_pid(project, thread_id) == process.pid)
            process.terminate()
            assert process.wait(5) != 0
        finally:
            process.kill()
        assert _awaiting_pid(project, thread_id) is None


class TestShowThreads:
    def test_threads(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        thread_id = runner.invoke(cli.main, ["comment", "1", "Q?"]).output.strip()
        engine = core.open_project(project)
        core.reply(
            engine.execution_options(**history.actor_option(models.Actor.USER)),
            int(thread_id),
            "line 1\nline 2",
        )
        utc = datetime.datetime(2026, 11, 25, 9, 42)
        with engine.begin() as connection:
            connection.execute(sqlalchemy.update(models.Comment).values(created_at=utc))
        engine.dispose()
        when = utc.replace(tzinfo=datetime.UTC).astimezone().strftime("%Y-%m-%d %H:%M")

        result = runner.invoke(cli.main, ["show", "1"])

        assert result.output.endswith(
            "## Goal\n\n(none)\n\n## Threads\n\n"
            f"### Thread #{thread_id}\n\n"
            f"**agent** ({when}): Q?\n\n"
            f"**user** ({when}): line 1\nline 2\n"
        )

    def test_threads_after_details(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "details", "1", "ctx"])
        runner.invoke(cli.main, ["comment", "1", "Q?"])

        output = runner.invoke(cli.main, ["show", "1"]).output

        assert output.index("## Details") < output.index("## Threads")

    def test_omits_threads_when_none(self, project: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["show", "1"])

        assert "## Threads" not in result.output


class TestShowPruned:
    def test_marks_pruned_goal(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        _branch_a_and_bee(runner)
        engine = core.open_project(project)
        with sqlalchemy.orm.Session(engine) as session:
            session.execute(
                sqlalchemy.update(models.Branch)
                .where(models.Branch.id == 2)
                .values(pruned_at=sqlalchemy.func.now())
            )
            session.commit()
        engine.dispose()

        result = runner.invoke(cli.main, ["show", "2"])

        assert result.exit_code == 0
        assert "Status: todo (pruned)\n" in result.output


class TestEditTitle:
    def test_happy_path(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])

        result = runner.invoke(cli.main, ["edit", "title", "2", "New"])

        assert result.exit_code == 0
        assert result.stdout == ""
        assert runner.invoke(cli.main, ["show", "2"]).output.startswith("# New (#2)\n")

    def test_rejects_empty_title(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])

        result = runner.invoke(cli.main, ["edit", "title", "2", ""])

        assert result.exit_code == 2
        assert runner.invoke(cli.main, ["show", "2"]).output.startswith("# A (#2)\n")

    def test_missing_goal(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["edit", "title", "99", "X"])

        assert result.exit_code == 1
        assert "does not exist" in result.output


class TestEditGoal:
    def test_happy_path(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["edit", "goal", "1", "Line 1\nLine 2"])

        assert result.exit_code == 0
        assert result.stdout == ""
        assert runner.invoke(cli.main, ["show", "1"]).output.endswith(
            "Line 1\nLine 2\n"
        )

    @pytest.mark.parametrize("dash", [["-"], []])
    def test_reads_stdin(self, project: pathlib.Path, dash: list[str]) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(
            cli.main, ["edit", "goal", "1", *dash], input=_STDIN_TEXT
        )

        assert result.exit_code == 0
        assert runner.invoke(cli.main, ["show", "1"]).output.endswith(_STDIN_TEXT)

    def test_allows_empty(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "goal", "1", "Something"])

        result = runner.invoke(cli.main, ["edit", "goal", "1", ""])

        assert result.exit_code == 0
        assert runner.invoke(cli.main, ["show", "1"]).output.endswith("(none)\n")

    def test_missing_goal(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["edit", "goal", "99", "X"])

        assert result.exit_code == 1
        assert "does not exist" in result.output


class TestEditDetails:
    def test_sets_details(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["edit", "details", "1", "ctx"])

        assert result.exit_code == 0
        assert result.stdout == ""
        assert runner.invoke(cli.main, ["show", "1"]).output.endswith(
            "## Goal\n\n(none)\n\n## Details\n\nctx\n"
        )

    @pytest.mark.parametrize("dash", [["-"], []])
    def test_reads_stdin(self, project: pathlib.Path, dash: list[str]) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(
            cli.main, ["edit", "details", "1", *dash], input=_STDIN_TEXT
        )

        assert result.exit_code == 0
        assert runner.invoke(cli.main, ["show", "1"]).output.endswith(
            "## Details\n\n" + _STDIN_TEXT
        )

    def test_append(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "details", "1", "a"])

        result = runner.invoke(cli.main, ["edit", "details", "1", "b", "--append"])

        assert result.exit_code == 0
        assert runner.invoke(cli.main, ["show", "1"]).output.endswith(
            "## Details\n\na\n\nb\n"
        )

    def test_missing_branch(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["edit", "details", "99", "x"])

        assert result.exit_code == 1
        assert "does not exist" in result.output


class TestAttachDocument:
    def test_happy_path(self, tree: pathlib.Path, in_tmp_path: pathlib.Path) -> None:
        (in_tmp_path / "docs").mkdir()
        (in_tmp_path / "docs" / "d.md").write_text("design")

        result = click.testing.CliRunner().invoke(
            cli.main, ["design", "2", "docs/d.md"]
        )

        assert result.exit_code == 0
        actual = core.get_branch(db.open_database(tree), 2).design
        assert actual == core.DocumentView(
            "docs/d.md", models.DocumentState.WAITING, None
        )
        assert _proposal_count(tree) == 0

    def test_path_stored_relative_to_root(
        self,
        tree: pathlib.Path,
        in_tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        (in_tmp_path / "docs").mkdir()
        (in_tmp_path / "docs" / "p.md").write_text("plan")
        monkeypatch.chdir(in_tmp_path / "docs")

        result = click.testing.CliRunner().invoke(cli.main, ["plan", "2", "p.md"])

        assert result.exit_code == 0
        plan = core.get_branch(db.open_database(tree), 2).plan
        assert plan is not None
        assert plan.path == "docs/p.md"

    @pytest.mark.parametrize(
        "path",
        [
            pytest.param("nope.md", id="missing"),
            pytest.param("../outside.md", id="outside"),
            pytest.param("/etc/hosts", id="absolute_outside"),
            pytest.param("docs", id="directory"),
        ],
    )
    def test_refuses_non_repo_file(
        self, tree: pathlib.Path, in_tmp_path: pathlib.Path, path: str
    ) -> None:
        (in_tmp_path / "docs").mkdir()
        (in_tmp_path.parent / "outside.md").write_text("x")

        result = click.testing.CliRunner().invoke(cli.main, ["design", "2", path])

        assert result.exit_code == 1
        assert "not a file in the project" in result.output
        assert core.get_branch(db.open_database(tree), 2).design is None

    def test_plan_before_design_approved_refused(
        self, tree: pathlib.Path, in_tmp_path: pathlib.Path
    ) -> None:
        (in_tmp_path / "d.md").write_text("design")
        (in_tmp_path / "p.md").write_text("plan")
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["design", "2", "d.md"])

        result = runner.invoke(cli.main, ["plan", "2", "p.md"])

        assert result.exit_code == 1
        assert "is not approved yet" in result.output

    def test_joins_open_draft(
        self, tree: pathlib.Path, in_tmp_path: pathlib.Path
    ) -> None:
        (in_tmp_path / "d.md").write_text("design")
        engine = db.open_database(tree)
        proposals.draft_if_needed(
            engine, proposals.Step("edit_title", {"branch_id": 2, "title": "X"})
        )

        result = click.testing.CliRunner().invoke(cli.main, ["design", "2", "d.md"])

        assert result.exit_code == 0
        assert "Added to draft proposal" in result.stderr
        assert core.get_branch(engine, 2).design is None

    def test_show_lists_documents(
        self, tree: pathlib.Path, in_tmp_path: pathlib.Path
    ) -> None:
        (in_tmp_path / "d.md").write_text("design")
        (in_tmp_path / "p.md").write_text("plan")
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["design", "2", "d.md"])
        user = db.open_database(tree, actor=models.Actor.USER)
        core.approve_document(user, 2, models.Document.DESIGN)
        runner.invoke(cli.main, ["plan", "2", "p.md"])
        core.approve_document(user, 2, models.Document.PLAN, models.BuildMode.SUBAGENTS)

        result = runner.invoke(cli.main, ["show", "2"])

        assert (
            "Estimate: -\nDesign: d.md (approved)\nPlan: p.md (approved · subagents)\n"
            in result.output
        )

    def test_show_without_documents(self, tree: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["show", "2"])

        assert "Design:" not in result.output


class TestAwaitBranch:
    def test_needs_session(self, tree: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["await-branch", "2"])

        assert result.exit_code == 1
        assert "runs inside a Claude Code session" in result.output

    def test_prints_pending_decision(
        self, tree: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = db.open_database(tree)
        core.link_session(engine, 2, "s1")
        core.attach_document(engine, 2, "design", "d.md")
        user = db.open_database(tree, actor=models.Actor.USER)
        core.approve_document(user, 2, models.Document.DESIGN)
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")

        result = click.testing.CliRunner().invoke(cli.main, ["await-branch", "2"])

        assert result.exit_code == 0
        assert result.output == (
            "Since your last turn the user changed #2: design approved. "
            "Run bonsai show 2.\n"
        )

    def test_refuses_other_branch(
        self, tree: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        core.link_session(db.open_database(tree), 2, "s1")
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")

        result = click.testing.CliRunner().invoke(cli.main, ["await-branch", "3"])

        assert result.exit_code == 1
        assert "is not this session's branch" in result.output

    def test_sigterm_clears_pid(self, tree: pathlib.Path) -> None:
        engine = db.open_database(tree)
        core.link_session(engine, 2, "s1")
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "from saikei import cli; cli.main()",
                "await-branch",
                "2",
            ],
            cwd=tree.parent.parent,
            env={**os.environ, "CLAUDE_CODE_SESSION_ID": "s1"},
        )
        try:
            assert wait_for(lambda: _cursor_pid(engine) == process.pid)
            process.terminate()
            assert process.wait(5) != 0
        finally:
            process.kill()
        assert _cursor_pid(engine) is None


def _cursor_pid(engine: sqlalchemy.Engine) -> int | None:
    with engine.connect() as connection:
        return connection.scalar(sqlalchemy.select(models.SessionCursor.awaiting_pid))


class TestDashText:
    """Free text starting with ``-`` is text, not an option (#89)."""

    @pytest.mark.parametrize(
        "args",
        [
            ["edit", "title", "1", "-x"],
            ["edit", "goal", "1", "- item\n- b"],
            ["edit", "details", "1", "- item\n- b"],
            ["branch", "1", "-x"],
            ["comment", "1", "- item\n- b"],
        ],
    )
    def test_accepted(self, project: pathlib.Path, args: list[str]) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, args)

        assert result.exit_code == 0, result.output
        shown = runner.invoke(cli.main, ["show", "2" if args[0] == "branch" else "1"])
        assert args[-1] in shown.output

    def test_reply(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        thread_id = runner.invoke(cli.main, ["comment", "1", "Q?"]).output.strip()

        result = runner.invoke(cli.main, ["reply", thread_id, "-x"])

        assert result.exit_code == 0, result.output
        assert "-x" in runner.invoke(cli.main, ["show", "1"]).output

    def test_append(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "details", "1", "x"])

        result = runner.invoke(cli.main, ["edit", "details", "1", "- a", "--append"])

        assert result.exit_code == 0, result.output
        engine = core.open_project(project)
        details = core.get_branch(engine, 1).details
        engine.dispose()
        assert details == "x\n\n- a"

    def test_misspelt_option_fails(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "details", "1", "x"])

        result = runner.invoke(cli.main, ["edit", "details", "1", "y", "--apend"])

        assert result.exit_code != 0
        engine = core.open_project(project)
        details = core.get_branch(engine, 1).details
        engine.dispose()
        assert details == "x"

    def test_init(self, in_tmp_path: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["init", "-Project"])

        assert result.exit_code == 0, result.output


class TestEditEstimate:
    def test_sets(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["edit", "estimate", "1", "m"])

        assert result.exit_code == 0
        assert result.output == ""
        show = runner.invoke(cli.main, ["show", "1"]).output
        assert "\nEstimate: M (~1 day)\n" in show

    def test_clears(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "estimate", "1", "S"])

        result = runner.invoke(cli.main, ["edit", "estimate", "1", "-"])

        assert result.exit_code == 0
        assert "\nEstimate: -\n" in runner.invoke(cli.main, ["show", "1"]).output

    def test_rejects_unknown_size(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["edit", "estimate", "1", "XXL"])

        assert result.exit_code == 2
        assert "\nEstimate: -\n" in runner.invoke(cli.main, ["show", "1"]).output

    def test_missing_branch(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["edit", "estimate", "99", "S"])

        assert result.exit_code == 1
        assert "does not exist" in result.output

    def test_list_shows_estimate_column(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])
        runner.invoke(cli.main, ["edit", "estimate", "1", "XL"])

        lines = runner.invoke(cli.main, ["list"]).output.splitlines()

        assert lines[0].split() == ["RANK", "ID", "STATUS", "EST", "TITLE", "PARENT"]
        estimates = {line.split()[1]: line.split()[3] for line in lines[1:]}
        assert estimates["1"] == "XL"
        assert set(estimates.values()) == {"XL", "-"}


@pytest.fixture
def move_project(in_tmp_path: pathlib.Path, accept_drafts: None) -> pathlib.Path:
    """Rows top first: C (4, child of A), A (2), B (3), Root (1); drafts are committed
    and accepted after each command."""
    make_project(in_tmp_path, (1, "A"), (1, "B"), (2, "C"))
    return in_tmp_path


def _order(project: pathlib.Path) -> list[tuple[int, int]]:
    engine = core.open_project(project)
    try:
        return [(view.rank, view.id) for view in core.list_branches(engine)]
    finally:
        engine.dispose()


class TestMove:
    @pytest.mark.parametrize(
        ("args", "expected"),
        [
            pytest.param(
                ["3", "--above", "4"], [(0, 3), (1, 4), (2, 2), (3, 1)], id="above"
            ),
            pytest.param(
                ["2", "--below", "3"], [(0, 4), (1, 3), (2, 2), (3, 1)], id="below"
            ),
            pytest.param(
                ["2", "--below", "3", "--with-children"],
                [(0, 3), (1, 4), (2, 2), (3, 1)],
                id="with_children",
            ),
        ],
    )
    def test_happy_path(
        self,
        move_project: pathlib.Path,
        args: list[str],
        expected: list[tuple[int, int]],
    ) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["move", *args])

        assert result.exit_code == 0
        assert result.stdout == ""
        assert _order(move_project) == expected

    def test_clamp_prints_message(self, move_project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["move", "4", "--below", "2"])

        assert result.exit_code == 0
        assert result.stdout == "placed directly above parent #2\n"

    @pytest.mark.parametrize(
        "args",
        [
            pytest.param(["3"], id="none"),
            pytest.param(["3", "--above", "2", "--below", "4"], id="two"),
        ],
    )
    def test_requires_exactly_one_option(
        self, move_project: pathlib.Path, args: list[str]
    ) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["move", *args])

        assert result.exit_code == 2
        assert _order(move_project) == [(0, 4), (1, 2), (2, 3), (3, 1)]

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            pytest.param(["99", "--above", "2"], "does not exist", id="missing"),
            pytest.param(["1", "--above", "2"], "trunk cannot be moved", id="trunk"),
            pytest.param(["5", "--above", "2"], "keep their place", id="done"),
            pytest.param(["2", "--above", "2"], "relative to itself", id="same"),
            pytest.param(["6", "--above", "2"], "is pruned", id="pruned"),
        ],
    )
    def test_refusals(
        self, move_project: pathlib.Path, args: list[str], message: str
    ) -> None:
        engine = core.open_project(move_project)
        core.create_branch(engine, 1, "Done")
        core.create_branch(engine, 1, "Pruned")
        with sqlalchemy.orm.Session(engine) as session:
            session.get_one(models.Branch, 5).status = models.Status.DONE
            session.get_one(models.Branch, 6).pruned_at = datetime.datetime(
                2026, 11, 23
            )
            session.commit()
        engine.dispose()
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["move", *args])

        assert result.exit_code == 1
        assert message in result.output


def _status(project: pathlib.Path, branch_id: int) -> models.Status:
    engine = core.open_project(project)
    try:
        return core.get_branch(engine, branch_id).status
    finally:
        engine.dispose()


class TestStatus:
    """``move_project`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, move_project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["status", "4", "doing"])

        assert result.exit_code == 0
        assert result.output == ""
        assert _status(move_project, 4) is models.Status.DOING

    def test_doing_with_side_effects_applies_once_accepted(
        self, move_project: pathlib.Path
    ) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["status", "3", "doing"])

        assert result.exit_code == 0
        assert result.stderr == HINT + "\n"
        assert _order(move_project) == [(0, 4), (1, 3), (2, 2), (3, 1)]
        assert _status(move_project, 3) is models.Status.DOING

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            pytest.param(["99", "done"], "branch 99 does not exist", id="missing"),
            pytest.param(
                ["2", "done"], "branch 2 has open sub-branches #4", id="open_children"
            ),
        ],
    )
    def test_refusals(
        self, move_project: pathlib.Path, args: list[str], message: str
    ) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["status", *args])

        assert result.exit_code == 1
        assert message in result.output

    def test_invalid_status(self, move_project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["status", "2", "finished"])

        assert result.exit_code == 2


class TestReparent:
    """``move_project`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, move_project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["reparent", "4", "3"])

        assert result.exit_code == 0
        assert result.stdout == ""
        show = runner.invoke(cli.main, ["show", "4"])
        assert "Parent: #3 B\n" in show.output
        assert [branch_id for _, branch_id in _order(move_project)] == [2, 4, 3, 1]

    @pytest.mark.parametrize(
        ("flags", "expected"),
        [
            pytest.param([], [4, 3, 2, 5, 1], id="alone"),
            pytest.param(["--with-children"], [3, 4, 2, 5, 1], id="with_children"),
        ],
    )
    def test_with_children(
        self, move_project: pathlib.Path, flags: list[str], expected: list[int]
    ) -> None:
        engine = core.open_project(move_project)
        core.create_branch(engine, 1, "D")
        engine.dispose()
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["reparent", "2", "5", *flags])

        assert result.exit_code == 0
        assert [branch_id for _, branch_id in _order(move_project)] == expected

    def test_doing_applies_side_effects_once_accepted(
        self, move_project: pathlib.Path
    ) -> None:
        engine = core.open_project(move_project)
        core.set_status(engine, 4, models.Status.DOING)
        engine.dispose()
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["reparent", "4", "3"])

        assert result.exit_code == 0
        show = runner.invoke(cli.main, ["show", "3"]).output
        assert "Status: doing\n" in show
        assert "Parent: #3 B\n" in runner.invoke(cli.main, ["show", "4"]).output

    def test_cycle_refused(self, move_project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["reparent", "2", "4"])

        assert result.exit_code == 1
        assert result.output == (
            "Error: branch 4 is 2 or under it; a branch cannot move under itself\n"
        )


class TestPrune:
    """``move_project`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, move_project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["prune", "2"])

        assert result.exit_code == 0
        assert result.stdout == ""
        assert [branch_id for _, branch_id in _order(move_project)] == [3, 1]

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            pytest.param(["99"], "branch 99 does not exist", id="missing"),
            pytest.param(["1"], "the trunk cannot be pruned", id="trunk"),
            pytest.param(["2"], "done branches cannot be pruned (#4)", id="done"),
        ],
    )
    def test_refusals(
        self, move_project: pathlib.Path, args: list[str], message: str
    ) -> None:
        engine = core.open_project(move_project)
        core.set_status(engine, 4, models.Status.DONE)
        engine.dispose()
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["prune", *args])

        assert result.exit_code == 1
        assert message in result.output


class TestHookSessionStart:
    def test_output_is_only_json(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["hook", "session-start"])

        assert result.exit_code == 0
        assert "additionalContext" in json.loads(result.stdout)["hookSpecificOutput"]

    def test_outside_project(self, in_tmp_path: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["hook", "session-start"])

        assert result.exit_code == 0
        assert result.stdout == ""


def _linked_project(folder: pathlib.Path) -> sqlalchemy.Engine:
    """Root (1) and A (2), A linked to session ``s1``; returns a user engine."""
    make_project(folder, (1, "A"))
    core.link_session(core.open_project(folder), 2, "s1")
    return db.open_database(folder / db.DATABASE_PATH, actor=models.Actor.USER)


def _hook(command: str, folder: pathlib.Path, **payload: str) -> click.testing.Result:
    stdin = json.dumps({"session_id": "s1", "cwd": str(folder), **payload})
    return click.testing.CliRunner().invoke(cli.main, ["hook", command], input=stdin)


_NOTE = "Since your last turn the user changed #2: goal. Run bonsai show 2."


class TestHookNote:
    def test_tool_done_reports_approval(self, tmp_path: pathlib.Path) -> None:
        user = _linked_project(tmp_path)
        core.attach_document(core.open_project(tmp_path), 2, "design", "d.md")
        core.approve_document(user, 2, models.Document.DESIGN)

        first = _hook("tool-done", tmp_path)
        second = _hook("tool-done", tmp_path)

        assert first.exit_code == 0
        assert json.loads(first.stdout) == {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": "Since your last turn the user changed #2: "
                "design approved. Run bonsai show 2.",
            }
        }
        assert (second.exit_code, second.stdout) == (0, "")

    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        core.edit_goal(_linked_project(tmp_path), 2, "new goal")

        result = _hook("prompt-submit", tmp_path)

        assert result.exit_code == 0
        assert json.loads(result.stdout) == {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": _NOTE,
            }
        }

    def test_prompt_without_changes_prints_nothing(
        self, tmp_path: pathlib.Path
    ) -> None:
        _linked_project(tmp_path)

        result = _hook("prompt-submit", tmp_path)

        assert (result.exit_code, result.stdout) == (0, "")

    def test_resume_prints_only_note(self, tmp_path: pathlib.Path) -> None:
        core.edit_goal(_linked_project(tmp_path), 2, "new goal")

        result = _hook("session-start", tmp_path, source="resume")

        assert result.exit_code == 0
        assert json.loads(result.stdout) == {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": _NOTE,
            }
        }

    def test_resume_without_changes_prints_nothing(
        self, tmp_path: pathlib.Path
    ) -> None:
        _linked_project(tmp_path)

        result = _hook("session-start", tmp_path, source="resume")

        assert (result.exit_code, result.stdout) == (0, "")

    def test_startup_prints_intro(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        core.edit_goal(_linked_project(tmp_path), 2, "new goal")
        monkeypatch.chdir(tmp_path)

        result = _hook("session-start", tmp_path, source="startup")

        context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("# Using bonsai")
        assert "Since your last turn" not in context


def _span_rows(folder: pathlib.Path) -> list[tuple[str, bool]]:
    engine = core.open_project(folder)
    with sqlalchemy.orm.Session(engine) as session:
        rows = [
            (span.session_id, span.ended_at is not None)
            for span in session.scalars(sqlalchemy.select(models.WorkSpan))
        ]
    engine.dispose()
    return rows


def _doing(folder: pathlib.Path, branch_id: int) -> None:
    engine = core.open_project(folder)
    try:
        core.link_session(engine, branch_id, "s1")
        core.set_status(engine, branch_id, models.Status.DOING)
    except core.StatusConfirmationNeededError as error:
        core.set_status(
            engine, branch_id, models.Status.DOING, confirmed=error.change.token
        )
    engine.dispose()


class TestHookTurns:
    def test_prompt_submit_then_stop_records_span(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])
        _doing(project, 2)
        payload = json.dumps({"session_id": "s1", "cwd": str(project)})

        started = runner.invoke(cli.main, ["hook", "prompt-submit"], input=payload)
        stopped = runner.invoke(cli.main, ["hook", "stop"], input=payload)

        assert (started.exit_code, started.output) == (0, "")
        assert (stopped.exit_code, stopped.output) == (0, "")
        assert _span_rows(project) == [("s1", True)]

    def test_outside_project(self, in_tmp_path: pathlib.Path) -> None:
        payload = json.dumps({"session_id": "s1", "cwd": str(in_tmp_path)})

        result = click.testing.CliRunner().invoke(
            cli.main, ["hook", "prompt-submit"], input=payload
        )

        assert (result.exit_code, result.output) == (0, "")

    def test_uses_payload_cwd(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / "project"
        make_project(folder, (1, "A"))
        _doing(folder, 2)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        payload = json.dumps({"session_id": "s1", "cwd": str(folder)})

        click.testing.CliRunner().invoke(
            cli.main, ["hook", "prompt-submit"], input=payload
        )

        assert _span_rows(folder) == [("s1", False)]

    @pytest.mark.parametrize(
        "payload",
        [
            pytest.param("", id="empty"),
            pytest.param("not json", id="not_json"),
            pytest.param("[]", id="not_object"),
            pytest.param('{"cwd": "."}', id="no_session"),
            pytest.param('{"session_id": 5, "cwd": "."}', id="session_not_str"),
        ],
    )
    @pytest.mark.parametrize("command", ["prompt-submit", "stop"])
    def test_bad_input_is_silent(
        self, project: pathlib.Path, command: str, payload: str
    ) -> None:
        click.testing.CliRunner().invoke(cli.main, ["branch", "1", "A"])
        _doing(project, 2)

        result = click.testing.CliRunner().invoke(
            cli.main, ["hook", command], input=payload
        )

        assert (result.exit_code, result.output) == (0, "")
        assert _span_rows(project) == []

    def test_stop_records_tokens(
        self, project: pathlib.Path, tmp_path: pathlib.Path
    ) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])
        _doing(project, 2)
        payload = {"session_id": "s1", "cwd": str(project)}
        runner.invoke(cli.main, ["hook", "prompt-submit"], input=json.dumps(payload))
        transcript = tmp_path / "session.jsonl"
        transcript.write_text(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                    "message": {"id": "m1", "usage": {"output_tokens": 42}},
                }
            )
            + "\n"
        )

        result = runner.invoke(
            cli.main,
            ["hook", "stop"],
            input=json.dumps({**payload, "transcript_path": str(transcript)}),
        )

        assert (result.exit_code, result.output) == (0, "")
        engine = core.open_project(project)
        with sqlalchemy.orm.Session(engine) as session:
            tokens = session.scalars(
                sqlalchemy.select(models.WorkSpan.output_tokens)
            ).all()
        engine.dispose()
        assert tokens == [42]

    def test_progress_hook_records_running_tokens(
        self, project: pathlib.Path, tmp_path: pathlib.Path
    ) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])
        _doing(project, 2)
        payload = {"session_id": "s1", "cwd": str(project)}
        runner.invoke(cli.main, ["hook", "prompt-submit"], input=json.dumps(payload))
        transcript = tmp_path / "session.jsonl"
        transcript.write_text(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                    "message": {"id": "m1", "usage": {"output_tokens": 7}},
                }
            )
            + "\n"
        )

        result = runner.invoke(
            cli.main,
            ["hook", "progress"],
            input=json.dumps({**payload, "transcript_path": str(transcript)}),
        )

        assert (result.exit_code, result.output) == (0, "")
        engine = core.open_project(project)
        tokens = core.get_branch(engine, 2).tokens
        engine.dispose()
        assert tokens == 7

    def test_progress_hook_unreadable_transcript(
        self, project: pathlib.Path, tmp_path: pathlib.Path
    ) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])
        _doing(project, 2)
        payload = {"session_id": "s1", "cwd": str(project)}
        runner.invoke(cli.main, ["hook", "prompt-submit"], input=json.dumps(payload))
        missing = str(tmp_path / "missing.jsonl")

        result = runner.invoke(
            cli.main,
            ["hook", "progress"],
            input=json.dumps({**payload, "transcript_path": missing}),
        )

        assert (result.exit_code, result.output) == (0, "")

    def test_progress_hook_without_transcript_path(self, project: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        payload = {"session_id": "s1", "cwd": str(project)}

        result = runner.invoke(
            cli.main, ["hook", "progress"], input=json.dumps(payload)
        )

        assert (result.exit_code, result.output) == (0, "")

    def _agent_payload(
        self, project: pathlib.Path, tmp_path: pathlib.Path
    ) -> dict[str, str]:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "A"])
        _doing(project, 2)
        payload = {"session_id": "s1", "cwd": str(project)}
        runner.invoke(cli.main, ["hook", "prompt-submit"], input=json.dumps(payload))
        agent_transcript = tmp_path / "agent-a1.jsonl"
        agent_transcript.write_text(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                    "message": {"id": "m1", "usage": {"output_tokens": 7}},
                }
            )
            + "\n"
        )
        return {
            **payload,
            "agent_id": "a1",
            "agent_transcript_path": str(agent_transcript),
        }

    def test_subagent_stop_records_agent(
        self, project: pathlib.Path, tmp_path: pathlib.Path
    ) -> None:
        payload = self._agent_payload(project, tmp_path)

        result = click.testing.CliRunner().invoke(
            cli.main, ["hook", "subagent-stop"], input=json.dumps(payload)
        )

        assert (result.exit_code, result.output) == (0, "")
        assert _agent_rows(project) == [("a1", 2, 7)]

    @pytest.mark.parametrize("missing", ["agent_id", "agent_transcript_path"])
    def test_subagent_stop_without_agent_fields(
        self, project: pathlib.Path, tmp_path: pathlib.Path, missing: str
    ) -> None:
        payload = self._agent_payload(project, tmp_path)
        del payload[missing]

        result = click.testing.CliRunner().invoke(
            cli.main, ["hook", "subagent-stop"], input=json.dumps(payload)
        )

        assert (result.exit_code, result.output) == (0, "")
        assert _agent_rows(project) == []


def _agent_rows(folder: pathlib.Path) -> list[tuple[str | None, int, int | None]]:
    engine = core.open_project(folder)
    with sqlalchemy.orm.Session(engine) as session:
        rows = [
            (span.agent_id, span.branch_id, span.output_tokens)
            for span in session.scalars(
                sqlalchemy.select(models.WorkSpan).where(
                    models.WorkSpan.agent_id.is_not(None)
                )
            )
        ]
    engine.dispose()
    return rows


class TestPluginInstall:
    def test_happy_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(plugin, "install", lambda: None)
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["plugin", "install"])

        assert result.exit_code == 0
        assert result.stdout == (
            "Installed bonsai plugin. Restart Claude Code to load it.\n"
        )

    def test_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fail() -> None:
            raise plugin.InstallError("claude failed")

        monkeypatch.setattr(plugin, "install", fail)
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["plugin", "install"])

        assert result.exit_code == 1
        assert "claude failed" in result.output


class TestUpgrade:
    def test_happy_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(upgrade, "upgrade", lambda: None)
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["upgrade"])

        assert result.exit_code == 0
        assert result.stdout == (
            "Upgraded saikei. Restart Claude Code to load the new plugin.\n"
        )

    def test_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fail() -> None:
            raise upgrade.UpgradeError("uv failed")

        monkeypatch.setattr(upgrade, "upgrade", fail)
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["upgrade"])

        assert result.exit_code == 1
        assert "uv failed" in result.output


def _prune(project: pathlib.Path, branch_id: int) -> None:
    engine = core.open_project(project)
    try:
        with pytest.raises(core.PruneConfirmationNeededError) as error:
            core.prune_branch(engine, branch_id)
        core.prune_branch(engine, branch_id, confirmed=error.value.change.token)
    finally:
        engine.dispose()


class TestCompost:
    """``move_project`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_empty(self, move_project: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["compost"])

        assert result.exit_code == 0
        assert result.output == "Compost is empty.\n"

    def test_newest_first_with_sub_branches(self, move_project: pathlib.Path) -> None:
        _prune(move_project, 2)
        _prune(move_project, 3)

        result = click.testing.CliRunner().invoke(cli.main, ["compost"])

        assert result.exit_code == 0
        assert result.output == "ID  TITLE\n 3  B\n 2  A\n 4    C\n"


class TestRestore:
    """``move_project`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, move_project: pathlib.Path) -> None:
        _prune(move_project, 2)

        result = click.testing.CliRunner().invoke(cli.main, ["restore", "2", "3"])

        assert result.exit_code == 0
        assert result.stdout == ""
        assert [branch_id for _, branch_id in _order(move_project)] == [4, 2, 3, 1]

    @pytest.mark.parametrize(
        ("args", "message"),
        [
            pytest.param(["99", "1"], "branch 99 does not exist", id="missing"),
            pytest.param(["3", "1"], "branch 3 is not in the compost", id="in-tree"),
            pytest.param(["2", "4"], "branch 4 is pruned", id="hidden-parent"),
        ],
    )
    def test_refusals(
        self, move_project: pathlib.Path, args: list[str], message: str
    ) -> None:
        _prune(move_project, 2)

        result = click.testing.CliRunner().invoke(cli.main, ["restore", *args])

        assert result.exit_code == 1
        assert message in result.output


@pytest.fixture
def tree(in_tmp_path: pathlib.Path) -> pathlib.Path:
    """Root (1) with A (2) and B (3), C (4) under A; nobody answers proposals."""
    return make_project(in_tmp_path, (1, "A"), (1, "B"), (2, "C"))


def _proposal_count(database: pathlib.Path) -> int:
    engine = db.open_database(database)
    with sqlalchemy.orm.Session(engine) as session:
        count = session.scalar(
            sqlalchemy.select(sqlalchemy.func.count()).select_from(models.Proposal)
        )
    engine.dispose()
    return count or 0


class TestProposals:
    def test_stale_prints_not_applied(self, tree: pathlib.Path) -> None:
        def edit_then_accept(engine: sqlalchemy.Engine, proposal_id: int) -> None:
            core.edit_goal(engine, 3, "changed")
            proposals.accept(engine, proposal_id)

        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "title", "2", "X"])
        with answering(tree, edit_then_accept):
            result = runner.invoke(cli.main, ["commit"])

        assert result.exit_code == 1
        assert "Not applied: the tree changed" in result.output

    def test_invalid_change_fails_without_proposal(self, tree: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["reparent", "2", "4"])

        assert result.exit_code == 1
        assert _proposal_count(tree) == 0

    def test_edit_details_append_is_direct(self, tree: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(
            cli.main, ["edit", "details", "2", "more", "--append"]
        )

        assert result.exit_code == 0
        assert _proposal_count(tree) == 0


HINT = (
    "Added to a draft proposal; nothing is applied yet. Add more changes, then send it "
    "to the user with bonsai commit (it waits for the answer: run it in the "
    "background), or drop it with bonsai discard."
)


class TestDrafts:
    def test_first_command_prints_hint(self, tree: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["branch", "1", "New"])

        assert result.exit_code == 0
        assert result.stdout == "5\n"
        assert result.stderr == HINT + "\n"

    def test_commit_accepted(self, tree: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["branch", "1", "New"])

        with answering(tree, proposals.accept):
            result = runner.invoke(cli.main, ["commit"])

        assert (result.exit_code, result.output) == (0, "Accepted\n")
        assert "# New (#5)" in runner.invoke(cli.main, ["show", "5"]).output

    @pytest.mark.parametrize(
        ("reason", "printed"), [("later", "Rejected: later"), ("", "Rejected")]
    )
    def test_commit_rejected_prints_reason(
        self, tree: pathlib.Path, reason: str, printed: str
    ) -> None:
        def reject(engine: sqlalchemy.Engine, proposal_id: int) -> None:
            proposals.reject(engine, proposal_id, reason)

        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "title", "2", "X"])

        with answering(tree, reject):
            result = runner.invoke(cli.main, ["commit"])

        assert result.exit_code == 1
        assert result.output.strip().endswith(printed)

    def test_doing_with_side_effects_is_drafted(self, tree: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["status", "3", "doing"])

        assert (result.exit_code, result.stdout) == (0, "")
        assert result.stderr == HINT + "\n"
        assert "Status: todo\n" in runner.invoke(cli.main, ["show", "3"]).output
        assert _proposal_count(tree) == 1

    def test_doing_without_side_effects_applies(self, tree: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["status", "4", "doing"])

        assert (result.exit_code, result.output) == (0, "")
        assert "Status: doing\n" in runner.invoke(cli.main, ["show", "4"]).output
        assert _proposal_count(tree) == 0

    def test_done_applies(self, tree: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["status", "3", "done"])

        assert (result.exit_code, result.output) == (0, "")
        assert "Status: done\n" in runner.invoke(cli.main, ["show", "3"]).output
        assert _proposal_count(tree) == 0

    def test_commit_without_draft(self, tree: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["commit"])

        assert result.exit_code == 1
        assert "there is no draft proposal" in result.output

    def test_discard(self, tree: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "title", "2", "X"])

        result = runner.invoke(cli.main, ["discard"])

        assert (result.exit_code, result.output) == (
            0,
            "Discarded the draft (1 change).\n",
        )
        assert _proposal_count(tree) == 0

    def test_free_command_direct_without_draft(self, tree: pathlib.Path) -> None:
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["edit", "estimate", "2", "s"])

        assert (result.exit_code, result.output) == (0, "")
        assert "Estimate: S" in runner.invoke(cli.main, ["show", "2"]).output
        assert _proposal_count(tree) == 0

    def test_free_command_joins_draft(self, tree: pathlib.Path) -> None:
        runner = click.testing.CliRunner()
        runner.invoke(cli.main, ["edit", "title", "2", "X"])

        result = runner.invoke(cli.main, ["edit", "estimate", "2", "s"])

        assert (result.exit_code, result.stdout) == (0, "")
        assert result.stderr == (
            "Added to draft proposal #1 (2 changes); nothing is applied yet.\n"
        )
        assert "Estimate: -" in runner.invoke(cli.main, ["show", "2"]).output

    def test_free_command_refused_while_waiting(self, tree: pathlib.Path) -> None:
        engine = db.open_database(tree)
        proposals.draft_if_needed(
            engine, proposals.Step("edit_title", {"branch_id": 2, "title": "X"})
        )
        proposal_id = proposals.commit(engine)
        engine.dispose()
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["edit", "estimate", "2", "s"])

        assert result.exit_code == 1
        assert f"proposal #{proposal_id} is waiting" in result.output
        assert "Estimate: -" in runner.invoke(cli.main, ["show", "2"]).output


def _draft_steps(database: pathlib.Path) -> list[dict[str, object]]:
    engine = db.open_database(database)
    with sqlalchemy.orm.Session(engine) as session:
        [draft] = session.scalars(sqlalchemy.select(models.Proposal)).all()
        steps = list(draft.operations)
    engine.dispose()
    return steps


class TestSessionClaim:
    def test_status_doing_claims_for_session(
        self, tree: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["status", "4", "doing"])

        assert result.exit_code == 0
        assert "Session: s1\n" in runner.invoke(cli.main, ["show", "4"]).output

    def test_status_doing_other_session_refused(
        self, tree: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = db.open_database(tree)
        core.set_status(engine, 4, models.Status.DOING, session_id="s1")
        core.set_status(engine, 4, models.Status.TODO)
        engine.dispose()
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s2")

        result = click.testing.CliRunner().invoke(cli.main, ["status", "4", "doing"])

        assert result.exit_code == 1
        assert "claude --resume s1" in result.output

    def test_show_without_session_has_no_line(self, tree: pathlib.Path) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["show", "4"])

        assert "Session:" not in result.output

    def test_drafted_status_carries_session(
        self, tree: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runner = click.testing.CliRunner()
        assert runner.invoke(cli.main, ["prune", "3"]).exit_code == 0
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")

        result = runner.invoke(cli.main, ["status", "4", "doing"])

        assert result.exit_code == 0
        assert _draft_steps(tree)[-1]["arguments"] == {
            "branch_id": 4,
            "status": "doing",
            "session_id": "s1",
        }

    def test_drafted_status_refused_for_other_session(
        self, tree: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = db.open_database(tree)
        core.set_status(engine, 2, models.Status.DOING, session_id="s2")
        engine.dispose()
        runner = click.testing.CliRunner()
        assert runner.invoke(cli.main, ["prune", "3"]).exit_code == 0
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")

        result = runner.invoke(cli.main, ["status", "2", "doing"])

        assert result.exit_code == 1
        assert "claude --resume s2" in result.output
        assert len(_draft_steps(tree)) == 1

    def test_accepted_draft_claims_branch(
        self, tree: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        runner = click.testing.CliRunner()
        assert runner.invoke(cli.main, ["prune", "3"]).exit_code == 0
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
        assert runner.invoke(cli.main, ["status", "4", "doing"]).exit_code == 0
        engine = db.open_database(tree)
        proposal_id = proposals.commit(engine)

        proposals.accept(engine, proposal_id)

        assert core.get_branch(engine, 4).session_id == "s1"
        engine.dispose()


class TestOwnedChanges:
    def test_create_prints_id_without_draft(
        self, tree: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = db.open_database(tree)
        core.link_session(engine, 2, "s1")
        with engine.begin() as connection:
            connection.execute(
                sqlalchemy.update(models.Branch)
                .where(models.Branch.id == 2)
                .values(owned=True)
            )
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")

        result = click.testing.CliRunner().invoke(cli.main, ["branch", "4", "New"])

        assert result.exit_code == 0
        assert result.output == "5\n"
        assert _proposal_count(tree) == 0

    def test_show_owned_lines(self, tree: pathlib.Path) -> None:
        engine = db.open_database(tree)
        with engine.begin() as connection:
            connection.execute(
                sqlalchemy.update(models.Branch)
                .where(models.Branch.id == 2)
                .values(owned=True)
            )
        runner = click.testing.CliRunner()

        owned = runner.invoke(cli.main, ["show", "2"]).output
        below = runner.invoke(cli.main, ["show", "4"]).output
        other = runner.invoke(cli.main, ["show", "3"]).output

        assert "\nEstimate: -\nOwned: yes\n" in owned
        assert "\nEstimate: -\nOwned by #2\n" in below
        assert "Owned" not in other

    def test_agent_option_takes_subtree(
        self, tree: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = db.open_database(tree)
        core.set_status(engine, 2, models.Status.DOING, session_id="s1")
        core.set_owned(engine, 2, True)
        engine.dispose()
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
        runner = click.testing.CliRunner()

        result = runner.invoke(cli.main, ["--agent=a", "status", "4", "doing"])

        assert result.exit_code == 0
        assert "\nHeld by agent a\n" in runner.invoke(cli.main, ["show", "4"]).output
        assert "Held by" not in runner.invoke(cli.main, ["show", "2"]).output
        refused = runner.invoke(cli.main, ["status", "4", "doing"])
        assert refused.exit_code == 1
        assert "#4 is held by subagent a until it stops" in refused.output

    def test_agent_option_hidden(self) -> None:
        result = click.testing.CliRunner().invoke(cli.main, ["--help"])

        assert "--agent" not in result.output

    def test_second_doing_path_refused(
        self, tree: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = db.open_database(tree)
        core.set_status(engine, 2, models.Status.DOING, session_id="s1")
        core.create_branch(engine, 2, "D")
        core.set_owned(engine, 2, True)
        engine.dispose()
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
        runner = click.testing.CliRunner()
        assert runner.invoke(cli.main, ["status", "4", "doing"]).exit_code == 0

        result = runner.invoke(cli.main, ["status", "5", "doing"])

        assert result.exit_code == 1
        assert "one doing path: set #4 done or todo first" in result.output


class TestPreToolHook:
    def _run(self, payload: dict[str, object]) -> str:
        result = click.testing.CliRunner().invoke(
            cli.main, ["hook", "pre-tool"], input=json.dumps(payload)
        )
        assert result.exit_code == 0
        return result.output

    def _bash(
        self, project: pathlib.Path, command: str, agent_id: str | None = "a"
    ) -> dict[str, object]:
        payload: dict[str, object] = {
            "session_id": "s1",
            "cwd": str(project),
            "tool_name": "Bash",
            "tool_input": {"command": command, "description": "d"},
        }
        if agent_id is not None:
            payload["agent_id"] = agent_id
        return payload

    def test_rewrites_bonsai(self, project: pathlib.Path) -> None:
        output = self._run(self._bash(project, "bonsai status 4 doing"))

        assert json.loads(output) == {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "updatedInput": {
                    "command": "bonsai --agent=a status 4 doing",
                    "description": "d",
                },
            }
        }

    def test_rewrites_each_command(self, project: pathlib.Path) -> None:
        output = self._run(
            self._bash(project, "cd x && bonsai show 4; bonsai list | head")
        )

        assert json.loads(output)["hookSpecificOutput"]["updatedInput"]["command"] == (
            "cd x && bonsai --agent=a show 4; bonsai --agent=a list | head"
        )

    def test_main_thread_silent(self, project: pathlib.Path) -> None:
        assert self._run(self._bash(project, "bonsai list", agent_id=None)) == ""

    def test_other_commands_silent(self, project: pathlib.Path) -> None:
        assert self._run(self._bash(project, "echo bonsai")) == ""
        assert self._run(self._bash(project, "bonsaix list")) == ""

    def test_other_tools_silent(self, project: pathlib.Path) -> None:
        payload = {**self._bash(project, "bonsai list"), "tool_name": "Read"}

        assert self._run(payload) == ""

    def test_subagent_stop_ends_claim(self, tree: pathlib.Path) -> None:
        engine = db.open_database(tree)
        core.set_status(engine, 2, models.Status.DOING, session_id="s1")
        core.set_owned(engine, 2, True)
        core.set_status(engine, 4, models.Status.DOING, session_id="s1", agent_id="a")
        payload = {"session_id": "s1", "cwd": str(tree), "agent_id": "a"}

        click.testing.CliRunner().invoke(
            cli.main, ["hook", "subagent-stop"], input=json.dumps(payload)
        )

        with sqlalchemy.orm.Session(engine) as session:
            assert ownership.held_by(session, 4) is None

    @pytest.mark.parametrize(
        ("command", "expected"),
        [
            ("cd x\nbonsai list", "cd x\nbonsai --agent=a list"),
            (
                "if true; then bonsai list; fi",
                "if true; then bonsai --agent=a list; fi",
            ),
            ("echo $(bonsai list)", "echo $(bonsai --agent=a list)"),
            ("(bonsai list)", "(bonsai --agent=a list)"),
        ],
    )
    def test_rewrites_command_shapes(
        self, project: pathlib.Path, command: str, expected: str
    ) -> None:
        output = self._run(self._bash(project, command))

        assert (
            json.loads(output)["hookSpecificOutput"]["updatedInput"]["command"]
            == expected
        )

    def test_rewrites_outside_project(self, tmp_path: pathlib.Path) -> None:
        output = self._run(self._bash(tmp_path, "bonsai list"))

        assert "bonsai --agent=a list" in output

    def test_subagent_stop_ends_claim_when_recording_fails(
        self,
        tree: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: pathlib.Path,
    ) -> None:
        engine = db.open_database(tree)
        core.set_status(engine, 2, models.Status.DOING, session_id="s1")
        core.set_owned(engine, 2, True)
        core.set_status(engine, 4, models.Status.DOING, session_id="s1", agent_id="a")

        def fail(*_arguments: object) -> None:
            raise RuntimeError("boom")

        monkeypatch.setattr(core, "record_agent", fail)
        payload = {
            "session_id": "s1",
            "cwd": str(tree),
            "agent_id": "a",
            "agent_transcript_path": str(tmp_path / "t.jsonl"),
        }

        click.testing.CliRunner().invoke(
            cli.main, ["hook", "subagent-stop"], input=json.dumps(payload)
        )

        with sqlalchemy.orm.Session(engine) as session:
            assert ownership.held_by(session, 4) is None


class _FakeDistribution:
    def __init__(self, direct_url: str | None) -> None:
        self.direct_url = direct_url

    def read_text(self, filename: str) -> str | None:
        assert filename == "direct_url.json"
        return self.direct_url


class TestIsDevInstall:
    @pytest.mark.parametrize(
        ("direct_url", "expected"),
        [
            pytest.param(
                '{"url": "file:///src/saikei", "dir_info": {"editable": true}}',
                True,
                id="editable_checkout",
            ),
            pytest.param(
                '{"url": "file:///src/saikei", "dir_info": {}}',
                False,
                id="installed_from_checkout",
            ),
            pytest.param(
                '{"url": "https://example.com/saikei.whl", "archive_info": {}}',
                False,
                id="installed_from_url",
            ),
            pytest.param(None, False, id="release_from_index"),
        ],
    )
    def test_happy_path(
        self, monkeypatch: pytest.MonkeyPatch, direct_url: str | None, expected: bool
    ) -> None:

        def distribution(name: str) -> _FakeDistribution:
            assert name == "saikei"
            return _FakeDistribution(direct_url)

        monkeypatch.setattr(cli.importlib.metadata, "distribution", distribution)

        actual = cli.is_dev_install()

        assert actual is expected

    def test_this_checkout_is_a_dev_install(self) -> None:
        assert cli.is_dev_install() is True
