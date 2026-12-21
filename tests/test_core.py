import concurrent.futures
import datetime
import json
import multiprocessing
import os
import pathlib
import subprocess
import sys
import threading

import alembic.command
import pytest
import sqlalchemy
import sqlalchemy.event
import sqlalchemy.orm
from conftest import make_project, wait_for

import saikei
from saikei import core, db, history, models, spans, transcript


class TestVersion:
    def test_happy_path(self) -> None:
        expected = saikei.__version__

        actual = core.version()

        assert actual == expected


class TestIsLocalHost:
    @pytest.mark.parametrize(
        "host",
        [
            pytest.param("127.0.0.1", id="ipv4_loopback"),
            pytest.param("localhost", id="localhost"),
            pytest.param("::1", id="ipv6_loopback"),
        ],
    )
    def test_happy_path(self, host: str) -> None:
        actual = core.is_local_host(host)

        assert actual is True

    @pytest.mark.parametrize(
        "host",
        [
            pytest.param("0.0.0.0", id="all_interfaces"),
            pytest.param("192.168.1.10", id="lan_address"),
        ],
    )
    def test_false_for_network_hosts(self, host: str) -> None:
        actual = core.is_local_host(host)

        assert actual is False


def _goals(engine: sqlalchemy.Engine) -> list[models.Branch]:
    with sqlalchemy.orm.Session(engine, expire_on_commit=False) as session:
        return list(session.scalars(sqlalchemy.select(models.Branch)))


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

        monkeypatch.setattr(core.importlib.metadata, "distribution", distribution)

        actual = core.is_dev_install()

        assert actual is expected

    def test_this_checkout_is_a_dev_install(self) -> None:
        assert core.is_dev_install() is True


class TestInitProject:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        expected = tmp_path / ".bonsai" / "bonsai.db"

        actual = core.init_project(tmp_path, "AiProjMan", "Build a tool")

        assert actual == expected
        assert actual.is_file()
        assert (tmp_path / ".bonsai" / ".gitignore").read_text() == "*\n"
        [root] = _goals(db.open_database(actual))
        assert root.title == "AiProjMan"
        assert root.goal == "Build a tool"
        assert root.parent_id is None
        assert root.rank == 0
        assert root.status is models.Status.TODO

    def test_refuses_existing_project(self, tmp_path: pathlib.Path) -> None:
        database = core.init_project(tmp_path, "First")
        before = database.read_bytes()

        with pytest.raises(core.ProjectExistsError):
            core.init_project(tmp_path, "Second")
        assert database.read_bytes() == before

    def test_allows_project_inside_another(self, tmp_path: pathlib.Path) -> None:
        inner = tmp_path / "sub"
        inner.mkdir()
        outer_database = core.init_project(tmp_path, "Outer")

        inner_database = core.init_project(inner, "Inner")

        assert outer_database.is_file()
        assert inner_database.is_file()

    def test_completes_leftover_folder(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / ".bonsai").mkdir()

        database = core.init_project(tmp_path, "Project")

        assert database.is_file()
        assert (tmp_path / ".bonsai" / ".gitignore").is_file()

    def test_failed_init_leaves_no_project(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("migration failed")

        with monkeypatch.context() as patch:
            patch.setattr(alembic.command, "upgrade", fail)
            with pytest.raises(RuntimeError):
                core.init_project(tmp_path, "First")

        database = core.init_project(tmp_path, "Second")

        assert [goal.title for goal in _goals(db.open_database(database))] == ["Second"]
        assert not [p for p in database.parent.iterdir() if ".init-" in p.name]

    def test_parallel_inits_create_one_root_goal(self, tmp_path: pathlib.Path) -> None:
        context = multiprocessing.get_context("spawn")

        with concurrent.futures.ProcessPoolExecutor(4, mp_context=context) as pool:
            results = list(pool.map(_init_and_report, [tmp_path] * 4))

        assert sorted(results) == ["exists", "exists", "exists", "ok"]
        assert len(_goals(core.open_project(tmp_path))) == 1

    @pytest.mark.parametrize(
        "title", [pytest.param("", id="empty"), pytest.param("   ", id="blank")]
    )
    def test_refuses_empty_title(self, tmp_path: pathlib.Path, title: str) -> None:
        with pytest.raises(core.EmptyTitleError):
            core.init_project(tmp_path, title)
        assert not (tmp_path / ".bonsai").exists()


class TestOpenProject:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        core.init_project(tmp_path, "Project")
        nested = tmp_path / "a" / "b"
        nested.mkdir(parents=True)

        engine = core.open_project(nested)

        assert [goal.title for goal in _goals(engine)] == ["Project"]

    def test_raises_outside_project(self, tmp_path: pathlib.Path) -> None:
        with pytest.raises(db.ProjectNotFoundError):
            core.open_project(tmp_path)


def _init_and_report(folder: pathlib.Path) -> str:
    try:
        core.init_project(folder, f"Project {folder}")
    except core.ProjectExistsError:
        return "exists"
    return "ok"


@pytest.fixture
def project_engine(tmp_path: pathlib.Path) -> sqlalchemy.Engine:
    make_project(tmp_path)
    return core.open_project(tmp_path)


def _root_id(engine: sqlalchemy.Engine) -> int:
    [root] = [goal for goal in _goals(engine) if goal.parent_id is None]
    return root.id


def _ranks(engine: sqlalchemy.Engine) -> dict[str, int]:
    return {goal.title: goal.rank for goal in _goals(engine)}


def _update(engine: sqlalchemy.Engine, title: str, **values: object) -> None:
    with sqlalchemy.orm.Session(engine) as session:
        session.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.title == title)
            .values(**values)
        )
        session.commit()


class TestCreateGoal:
    def test_happy_path(self, project_engine: sqlalchemy.Engine) -> None:
        root_id = _root_id(project_engine)

        branch_id = core.create_branch(project_engine, root_id, "Child", "Do it")

        with sqlalchemy.orm.Session(project_engine) as session:
            child = session.get_one(models.Branch, branch_id)
            assert child.parent_id == root_id
            assert child.title == "Child"
            assert child.goal == "Do it"
            assert child.status is models.Status.TODO
            assert child.rank == -1
        assert _ranks(project_engine)["Root"] == 0

    def test_places_directly_above_parent_keeping_order(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        root_id = _root_id(project_engine)
        a_id = core.create_branch(project_engine, root_id, "A")
        core.create_branch(project_engine, root_id, "B")

        core.create_branch(project_engine, a_id, "C")

        ranks = _ranks(project_engine)
        assert ranks == {"Root": 0, "B": -1, "A": -2, "C": -3}
        assert sorted(ranks, key=ranks.__getitem__) == ["C", "A", "B", "Root"]

    def test_refuses_missing_parent(self, project_engine: sqlalchemy.Engine) -> None:
        before = _ranks(project_engine)

        with pytest.raises(core.BranchNotFoundError):
            core.create_branch(project_engine, 999, "Orphan")
        assert _ranks(project_engine) == before

    def test_refuses_pruned_parent(self, project_engine: sqlalchemy.Engine) -> None:
        child_id = core.create_branch(project_engine, _root_id(project_engine), "Old")
        _update(project_engine, "Old", pruned_at=datetime.datetime(2026, 11, 22))
        before = _ranks(project_engine)

        with pytest.raises(core.BranchPrunedError, match=r"^branch \d+ is pruned$"):
            core.create_branch(project_engine, child_id, "New")
        assert _ranks(project_engine) == before

    def test_refuses_hidden_parent(self, project_engine: sqlalchemy.Engine) -> None:
        old_id = core.create_branch(project_engine, _root_id(project_engine), "Old")
        child_id = core.create_branch(project_engine, old_id, "Child")
        _update(project_engine, "Old", pruned_at=datetime.datetime(2026, 11, 22))
        before = _ranks(project_engine)

        with pytest.raises(core.BranchPrunedError, match=r"^branch \d+ is pruned$"):
            core.create_branch(project_engine, child_id, "New")
        assert _ranks(project_engine) == before

    def test_refuses_done_parent(self, project_engine: sqlalchemy.Engine) -> None:
        child_id = core.create_branch(
            project_engine, _root_id(project_engine), "Finished"
        )
        _update(project_engine, "Finished", status=models.Status.DONE)
        before = _ranks(project_engine)

        with pytest.raises(
            core.BranchDoneError,
            match="a done branch cannot get new sub-branches",
        ):
            core.create_branch(project_engine, child_id, "New")
        assert _ranks(project_engine) == before

    def test_concurrent_branch_keeps_child_above_parent(
        self, tmp_path: pathlib.Path, project_engine: sqlalchemy.Engine
    ) -> None:
        # right before this connection writes the new branch, another connection branches
        root_id = _root_id(project_engine)
        parent_id = core.create_branch(project_engine, root_id, "Parent")
        other_engine = core.open_project(tmp_path)
        other = threading.Thread(
            target=core.create_branch, args=(other_engine, root_id, "Other")
        )

        def interleave(*args: object) -> None:
            statement = args[2]
            if (
                isinstance(statement, str)
                and statement.startswith("INSERT INTO branch")
                and not other.is_alive()
            ):
                other.start()
                # Without a lock held, the other branch completes within this wait.
                other.join(timeout=0.3)

        sqlalchemy.event.listen(project_engine, "before_cursor_execute", interleave)

        child_id = core.create_branch(project_engine, parent_id, "Child")
        other.join()

        with sqlalchemy.orm.Session(project_engine) as session:
            child = session.get_one(models.Branch, child_id)
            parent = session.get_one(models.Branch, parent_id)
            assert child.rank < parent.rank
        assert "Other" in _ranks(project_engine)

    @pytest.mark.parametrize(
        "title", [pytest.param("", id="empty"), pytest.param("   ", id="blank")]
    )
    def test_refuses_empty_title(
        self, project_engine: sqlalchemy.Engine, title: str
    ) -> None:
        before = _ranks(project_engine)

        with pytest.raises(core.EmptyTitleError):
            core.create_branch(project_engine, _root_id(project_engine), title)
        assert _ranks(project_engine) == before


@pytest.fixture
def tree(project_engine: sqlalchemy.Engine) -> dict[str, int]:
    """Root with children A and B; stored ranks A -2, B -1, Root 0."""
    root_id = _root_id(project_engine)
    a_id = core.create_branch(project_engine, root_id, "A")
    b_id = core.create_branch(project_engine, root_id, "B")
    return {"Root": root_id, "A": a_id, "B": b_id}


class TestListGoals:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        expected = [
            (0, tree["A"], "A", tree["Root"]),
            (1, tree["B"], "B", tree["Root"]),
            (2, tree["Root"], "Root", None),
        ]

        views = core.list_branches(project_engine)

        assert [(v.rank, v.id, v.title, v.parent_id) for v in views] == expected

    def test_hides_done_by_default(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", status=models.Status.DONE)

        default = core.list_branches(project_engine)
        everything = core.list_branches(project_engine, include_done=True)

        assert [(v.rank, v.title) for v in default] == [(0, "B"), (1, "Root")]
        assert [v.title for v in everything] == ["A", "B", "Root"]

    def test_hides_pruned(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 23))

        views = core.list_branches(project_engine, include_done=True)

        assert [v.title for v in views] == ["B", "Root"]

    def test_hides_pruned_subtree(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.create_branch(project_engine, tree["A"], "A1")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 23))

        views = core.list_branches(project_engine, include_done=True)

        assert [v.title for v in views] == ["B", "Root"]


class TestGetGoal:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        c_id = core.create_branch(project_engine, tree["A"], "C", "Do C")

        details = core.get_branch(project_engine, c_id)

        assert details == core.BranchDetails(
            id=c_id,
            title="C",
            goal="Do C",
            details="",
            status=models.Status.TODO,
            parent=core.BranchRef(tree["A"], "A", models.Status.TODO),
            children=(),
            pruned=False,
            threads=(),
        )

    def test_root_with_children(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        details = core.get_branch(project_engine, tree["Root"])

        assert details.parent is None
        assert details.children == (
            core.BranchRef(tree["A"], "A", models.Status.TODO),
            core.BranchRef(tree["B"], "B", models.Status.TODO),
        )

    def test_leaves_out_pruned_children(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 23))

        details = core.get_branch(project_engine, tree["Root"])

        assert details.children == (core.BranchRef(tree["B"], "B", models.Status.TODO),)

    def test_shows_done_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", status=models.Status.DONE)

        details = core.get_branch(project_engine, tree["A"])

        assert details.status is models.Status.DONE

    def test_raises_for_missing_goal(self, project_engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.BranchNotFoundError):
            core.get_branch(project_engine, 999)


class TestRequireSingleLineTitle:
    @pytest.mark.parametrize(
        "title",
        [
            pytest.param("Two\nlines", id="newline"),
            pytest.param("Tab\there", id="tab"),
            pytest.param("Escape\x1b[31m", id="control_character"),
        ],
    )
    def test_create_goal_refuses(
        self, project_engine: sqlalchemy.Engine, title: str
    ) -> None:
        with pytest.raises(core.InvalidTitleError, match="single line"):
            core.create_branch(project_engine, _root_id(project_engine), title)

    def test_init_project_refuses(self, tmp_path: pathlib.Path) -> None:
        with pytest.raises(core.InvalidTitleError):
            core.init_project(tmp_path, "Two\nlines")
        assert not (tmp_path / ".bonsai").exists()

    def test_empty_title_is_an_invalid_title(self) -> None:
        assert issubclass(core.EmptyTitleError, core.InvalidTitleError)


class TestGetGoalPruned:
    def test_marks_pruned_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 23))

        pruned = core.get_branch(project_engine, tree["A"])
        live = core.get_branch(project_engine, tree["B"])

        assert pruned.pruned is True
        assert live.pruned is False


class TestTreeNodes:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.create_branch(project_engine, tree["A"], "C")
        _update(project_engine, "B", status=models.Status.DONE)

        nodes = core.tree_nodes(project_engine)

        assert sorted(n.title for n in nodes) == ["A", "B", "C", "Root"]
        assert {n.title: n.status for n in nodes}["B"] is models.Status.DONE

    def test_hides_pruned_subtree(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.create_branch(project_engine, tree["A"], "C")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 23))

        nodes = core.tree_nodes(project_engine)

        assert sorted(n.title for n in nodes) == ["B", "Root"]

    def test_include_keeps_pruned(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        c = core.create_branch(project_engine, tree["A"], "C")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 23))

        with sqlalchemy.orm.Session(project_engine) as session:
            nodes = core.layout_nodes(session, include={tree["A"], c})

        assert sorted(n.title for n in nodes) == ["A", "B", "C", "Root"]

    def test_awaiting(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        live = core.start_thread(project_engine, tree["A"], "Q?")
        dead = core.start_thread(project_engine, tree["B"], "Q?")
        core.start_thread(project_engine, tree["B"], "idle")
        _set_pid(project_engine, live, os.getpid())
        _set_pid(project_engine, dead, _dead_pid())

        nodes = core.tree_nodes(project_engine)

        assert {n.title: n.awaiting for n in nodes} == {
            "Root": False,
            "A": True,
            "B": False,
        }

    def test_awaiting_waiting_document(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")
        core.attach_document(project_engine, tree["B"], "design", "d.md")
        core.approve_document(user_engine, tree["B"], models.Document.DESIGN)

        nodes = core.tree_nodes(project_engine)

        assert {n.title: n.awaiting for n in nodes} == {
            "Root": False,
            "A": True,
            "B": False,
        }

    def test_awaiting_branch_wait(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.link_session(project_engine, tree["A"], "live")
        core.link_session(project_engine, tree["B"], "dead")
        with project_engine.begin() as connection:
            for session_id, pid in (("live", os.getpid()), ("dead", _dead_pid())):
                connection.execute(
                    sqlalchemy.update(models.SessionCursor)
                    .where(models.SessionCursor.session_id == session_id)
                    .values(awaiting_pid=pid)
                )

        nodes = core.tree_nodes(project_engine)

        assert {n.title: n.awaiting for n in nodes} == {
            "Root": False,
            "A": True,
            "B": False,
        }


class TestEditTitle:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.edit_title(project_engine, tree["A"], "A2")

        assert core.get_branch(project_engine, tree["A"]).title == "A2"

    @pytest.mark.parametrize(
        "title",
        [
            pytest.param("", id="empty"),
            pytest.param("   ", id="blank"),
            pytest.param("a\nb", id="multiline"),
        ],
    )
    def test_refuses_invalid_title(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int], title: str
    ) -> None:
        with pytest.raises(core.InvalidTitleError):
            core.edit_title(project_engine, tree["A"], title)
        assert core.get_branch(project_engine, tree["A"]).title == "A"

    def test_refuses_missing_goal(self, project_engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.BranchNotFoundError):
            core.edit_title(project_engine, 999, "X")

    def test_refuses_pruned_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        with pytest.raises(core.BranchPrunedError):
            core.edit_title(project_engine, tree["A"], "X")
        assert core.get_branch(project_engine, tree["A"]).title == "A"

    def test_refuses_hidden_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        child_id = core.create_branch(project_engine, tree["A"], "A1")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        with pytest.raises(core.BranchPrunedError):
            core.edit_title(project_engine, child_id, "X")
        assert core.get_branch(project_engine, child_id).title == "A1"

    def test_edits_done_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", status=models.Status.DONE)

        core.edit_title(project_engine, tree["A"], "Finished A")

        assert core.get_branch(project_engine, tree["A"]).title == "Finished A"


def _comments(thread: core.ThreadView) -> list[tuple[models.Actor, str]]:
    return [(comment.author, comment.text) for comment in thread.comments]


def _change_count(engine: sqlalchemy.Engine) -> int:
    with sqlalchemy.orm.Session(engine) as session:
        return len(session.scalars(sqlalchemy.select(models.Change)).all())


class TestThreads:
    def test_start_thread(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")

        [thread] = core.get_branch(project_engine, tree["A"]).threads
        assert thread.id == thread_id
        assert _comments(thread) == [(models.Actor.AGENT, "Q?")]

    def test_no_threads_by_default(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        assert core.get_branch(project_engine, tree["A"]).threads == ()

    def test_reply_appends(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")

        core.reply(project_engine, thread_id, "line 1\nline 2")

        [thread] = core.get_branch(project_engine, tree["A"]).threads
        assert _comments(thread) == [
            (models.Actor.AGENT, "Q?"),
            (models.Actor.AGENT, "line 1\nline 2"),
        ]

    def test_reply_returns_comment_id(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")

        comment_id = core.reply(project_engine, thread_id, "R")

        [thread] = core.get_branch(project_engine, tree["A"]).threads
        assert thread.comments[-1].id == comment_id

    def test_threads_oldest_first(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        first = core.start_thread(project_engine, tree["A"], "one")
        second = core.start_thread(project_engine, tree["A"], "two")

        threads = core.get_branch(project_engine, tree["A"]).threads

        assert [thread.id for thread in threads] == [first, second]

    def test_threads_belong_to_their_branch(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.start_thread(project_engine, tree["A"], "on A")

        assert core.get_branch(project_engine, tree["B"]).threads == ()

    def test_web_engine_author_is_user(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        user = project_engine.execution_options(
            **history.actor_option(models.Actor.USER)
        )
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")

        core.reply(user, thread_id, "A!")

        [thread] = core.get_branch(project_engine, tree["A"]).threads
        assert _comments(thread)[-1] == (models.Actor.USER, "A!")

    def test_empty_text_refused(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")

        with pytest.raises(core.EmptyCommentError):
            core.start_thread(project_engine, tree["A"], "  \n")
        with pytest.raises(core.EmptyCommentError):
            core.reply(project_engine, thread_id, "")

        [thread] = core.get_branch(project_engine, tree["A"]).threads
        assert len(thread.comments) == 1

    def test_missing_branch(self, project_engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.BranchNotFoundError):
            core.start_thread(project_engine, 999, "Q?")

    def test_pruned_branch(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 25))

        with pytest.raises(core.BranchPrunedError):
            core.start_thread(project_engine, tree["A"], "again")
        with pytest.raises(core.BranchPrunedError):
            core.reply(project_engine, thread_id, "R")

    def test_missing_thread(self, project_engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.ThreadNotFoundError):
            core.reply(project_engine, 999, "R")

    def test_done_branch_allowed(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", status=models.Status.DONE)

        thread_id = core.start_thread(project_engine, tree["A"], "Q?")
        core.reply(project_engine, thread_id, "R")

        [thread] = core.get_branch(project_engine, tree["A"]).threads
        assert len(thread.comments) == 2

    def test_not_in_history(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        before = _change_count(project_engine)

        thread_id = core.start_thread(project_engine, tree["A"], "Q?")
        core.reply(project_engine, thread_id, "R")

        assert _change_count(project_engine) == before


def _set_pid(engine: sqlalchemy.Engine, thread_id: int, pid: int | None) -> None:
    with sqlalchemy.orm.Session(engine) as session:
        session.execute(
            sqlalchemy.update(models.Thread)
            .where(models.Thread.id == thread_id)
            .values(awaiting_pid=pid)
        )
        session.commit()


def _pid(engine: sqlalchemy.Engine, thread_id: int) -> int | None:
    with sqlalchemy.orm.Session(engine) as session:
        thread = session.get(models.Thread, thread_id)
        assert thread is not None
        return thread.awaiting_pid


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait()
    return process.pid


class _Await:
    """``await_reply`` running in a background thread."""

    def __init__(self, engine: sqlalchemy.Engine, thread_id: int) -> None:
        self.result: tuple[core.CommentView, ...] | None = None
        self.error: BaseException | None = None

        def run() -> None:
            try:
                self.result = core.await_reply(engine, thread_id, poll_seconds=0.01)
            except BaseException as error:  # noqa: BLE001 - handed to the test
                self.error = error

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def join(self) -> None:
        self._thread.join(timeout=5)
        assert not self._thread.is_alive()


@pytest.fixture
def user_engine(project_engine: sqlalchemy.Engine) -> sqlalchemy.Engine:
    return project_engine.execution_options(**history.actor_option(models.Actor.USER))


class TestAwaitReply:
    def test_returns_existing_reply(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")
        core.reply(user_engine, thread_id, "A!")

        replies = core.await_reply(project_engine, thread_id)

        assert [(c.author, c.text) for c in replies] == [(models.Actor.USER, "A!")]
        assert _pid(project_engine, thread_id) is None

    def test_blocks_until_reply(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")

        waiting = _Await(project_engine, thread_id)
        assert wait_for(lambda: _pid(project_engine, thread_id) == os.getpid())
        [thread] = core.get_branch(project_engine, tree["A"]).threads
        assert thread.awaiting
        comment_id = core.reply(user_engine, thread_id, "A!")
        waiting.join()

        assert waiting.error is None
        assert waiting.result is not None
        assert [c.id for c in waiting.result] == [comment_id]
        assert _pid(project_engine, thread_id) is None

    def test_waits_again_after_agent_reply(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")
        core.reply(user_engine, thread_id, "first")
        core.reply(project_engine, thread_id, "follow-up?")

        waiting = _Await(project_engine, thread_id)
        assert wait_for(lambda: _pid(project_engine, thread_id) == os.getpid())
        core.reply(user_engine, thread_id, "second")
        waiting.join()

        assert waiting.result is not None
        assert [c.text for c in waiting.result] == ["second"]

    def test_returns_several_replies(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")
        core.reply(user_engine, thread_id, "a")
        core.reply(user_engine, thread_id, "b")

        replies = core.await_reply(project_engine, thread_id)

        assert [c.text for c in replies] == ["a", "b"]

    def test_pruned_while_waiting(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")

        waiting = _Await(project_engine, thread_id)
        assert wait_for(lambda: _pid(project_engine, thread_id) == os.getpid())
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 25))
        waiting.join()

        assert isinstance(waiting.error, core.BranchPrunedError)
        assert _pid(project_engine, thread_id) is None

    def test_pruned_at_start(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 25))
        writes: list[str] = []
        sqlalchemy.event.listen(
            project_engine.engine,
            "before_cursor_execute",
            lambda *args: writes.append(args[2]) if "UPDATE" in args[2] else None,
        )

        with pytest.raises(core.BranchPrunedError):
            core.await_reply(project_engine, thread_id)
        assert writes == []

    def test_missing_thread(self, project_engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.ThreadNotFoundError):
            core.await_reply(project_engine, 999)

    def test_keeps_foreign_pid(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")

        waiting = _Await(project_engine, thread_id)
        assert wait_for(lambda: _pid(project_engine, thread_id) == os.getpid())
        _set_pid(project_engine, thread_id, 1)
        core.reply(user_engine, thread_id, "A!")
        waiting.join()

        assert waiting.error is None
        assert _pid(project_engine, thread_id) == 1

    def test_awaiting_dead_pid(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")
        _set_pid(project_engine, thread_id, _dead_pid())

        [thread] = core.get_branch(project_engine, tree["A"]).threads

        assert thread.awaiting is False

    def test_not_awaiting_by_default(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.start_thread(project_engine, tree["A"], "Q?")

        [thread] = core.get_branch(project_engine, tree["A"]).threads

        assert thread.awaiting is False

    def test_not_in_history(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        thread_id = core.start_thread(project_engine, tree["A"], "Q?")
        before = _change_count(project_engine)

        waiting = _Await(project_engine, thread_id)
        assert wait_for(lambda: _pid(project_engine, thread_id) == os.getpid())
        core.reply(user_engine, thread_id, "A!")
        waiting.join()

        assert _change_count(project_engine) == before


class TestEditDetails:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.edit_details(project_engine, tree["A"], "line 1\nline 2")

        assert core.get_branch(project_engine, tree["A"]).details == "line 1\nline 2"

    def test_default_empty(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        assert core.get_branch(project_engine, tree["A"]).details == ""

    def test_append_to_empty(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.edit_details(project_engine, tree["A"], "first", append=True)

        assert core.get_branch(project_engine, tree["A"]).details == "first"

    def test_append_adds_blank_line(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.edit_details(project_engine, tree["A"], "first")

        core.edit_details(project_engine, tree["A"], "second", append=True)

        assert core.get_branch(project_engine, tree["A"]).details == "first\n\nsecond"

    def test_refuses_missing(self, project_engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.BranchNotFoundError):
            core.edit_details(project_engine, 999, "X")

    def test_refuses_pruned(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        with pytest.raises(core.BranchPrunedError):
            core.edit_details(project_engine, tree["A"], "X")
        assert core.get_branch(project_engine, tree["A"]).details == ""


WAITING = models.DocumentState.WAITING
APPROVED = models.DocumentState.APPROVED
CHANGES = models.DocumentState.CHANGES
DESIGN = models.Document.DESIGN
PLAN = models.Document.PLAN
SUBAGENTS = models.BuildMode.SUBAGENTS


class TestAttachDocument:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")

        actual = core.get_branch(project_engine, tree["A"]).design

        assert actual == core.DocumentView("d.md", WAITING, None)

    def test_none_attached(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        branch = core.get_branch(project_engine, tree["A"])

        assert (branch.design, branch.plan) == (None, None)

    def test_again_after_changes_sets_waiting(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")
        core.request_changes(user_engine, tree["A"], DESIGN, "shorter")

        core.attach_document(project_engine, tree["A"], "design", "d2.md")

        actual = core.get_branch(project_engine, tree["A"]).design
        assert actual == core.DocumentView("d2.md", WAITING, None)

    def test_plan_refused_while_design_not_approved(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")

        with pytest.raises(core.DesignNotApprovedError):
            core.attach_document(project_engine, tree["A"], "plan", "p.md")
        assert core.get_branch(project_engine, tree["A"]).plan is None

    def test_plan_allowed_without_design(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.attach_document(project_engine, tree["A"], "plan", "p.md")

        actual = core.get_branch(project_engine, tree["A"]).plan
        assert actual == core.DocumentView("p.md", WAITING, None)

    def test_plan_again_clears_build(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "plan", "p.md")
        core.approve_document(user_engine, tree["A"], PLAN, SUBAGENTS)

        core.attach_document(project_engine, tree["A"], "plan", "p.md")

        actual = core.get_branch(project_engine, tree["A"]).plan
        assert actual == core.DocumentView("p.md", WAITING, None)

    def test_refuses_pruned(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        with pytest.raises(core.BranchPrunedError):
            core.attach_document(project_engine, tree["A"], "design", "d.md")


class TestApproveDocument:
    def test_happy_path(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")

        core.approve_document(user_engine, tree["A"], DESIGN)

        actual = core.get_branch(project_engine, tree["A"]).design
        assert actual == core.DocumentView("d.md", APPROVED, None)

    def test_plan_with_build(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "plan", "p.md")

        core.approve_document(user_engine, tree["A"], PLAN, SUBAGENTS)

        actual = core.get_branch(project_engine, tree["A"]).plan
        assert actual == core.DocumentView("p.md", APPROVED, SUBAGENTS)

    def test_plan_needs_build(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "plan", "p.md")

        with pytest.raises(core.BuildModeError):
            core.approve_document(user_engine, tree["A"], PLAN)
        assert core.get_branch(project_engine, tree["A"]).plan == core.DocumentView(
            "p.md", WAITING, None
        )

    def test_design_with_build_refused(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")

        with pytest.raises(core.BuildModeError):
            core.approve_document(user_engine, tree["A"], DESIGN, SUBAGENTS)

    def test_refuses_none_attached(
        self, user_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        with pytest.raises(core.DocumentNotWaitingError):
            core.approve_document(user_engine, tree["A"], DESIGN)

    def test_refuses_already_approved(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")
        core.approve_document(user_engine, tree["A"], DESIGN)

        with pytest.raises(core.DocumentNotWaitingError):
            core.approve_document(user_engine, tree["A"], DESIGN)

    def test_undo_restores_waiting(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")
        core.approve_document(user_engine, tree["A"], DESIGN)

        core.undo(user_engine)

        actual = core.get_branch(project_engine, tree["A"]).design
        assert actual == core.DocumentView("d.md", WAITING, None)


class TestRequestChanges:
    def test_happy_path(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")

        thread_id = core.request_changes(user_engine, tree["A"], DESIGN, "shorter")

        branch = core.get_branch(project_engine, tree["A"])
        assert branch.design == core.DocumentView("d.md", CHANGES, None)
        [thread] = branch.threads
        assert (thread.id, _comments(thread)) == (
            thread_id,
            [(models.Actor.USER, "shorter")],
        )

    def test_undo_keeps_thread(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")
        core.request_changes(user_engine, tree["A"], DESIGN, "shorter")

        core.undo(user_engine)

        branch = core.get_branch(project_engine, tree["A"])
        assert branch.design == core.DocumentView("d.md", WAITING, None)
        assert [_comments(t) for t in branch.threads] == [
            [(models.Actor.USER, "shorter")]
        ]

    def test_refuses_empty_reason(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")

        with pytest.raises(core.EmptyCommentError):
            core.request_changes(user_engine, tree["A"], DESIGN, "  ")
        branch = core.get_branch(project_engine, tree["A"])
        assert (branch.design, branch.threads) == (
            core.DocumentView("d.md", WAITING, None),
            (),
        )

    def test_refuses_not_waiting(
        self, user_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        with pytest.raises(core.DocumentNotWaitingError):
            core.request_changes(user_engine, tree["A"], PLAN, "why")

    def test_refuses_pruned(
        self,
        project_engine: sqlalchemy.Engine,
        user_engine: sqlalchemy.Engine,
        tree: dict[str, int],
    ) -> None:
        core.attach_document(project_engine, tree["A"], "design", "d.md")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        with pytest.raises(core.BranchPrunedError):
            core.request_changes(user_engine, tree["A"], DESIGN, "why")
        with pytest.raises(core.BranchPrunedError):
            core.approve_document(user_engine, tree["A"], DESIGN)


class TestEditEstimate:
    def test_sets_and_shows_everywhere(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.edit_estimate(project_engine, tree["A"], models.Size.M)

        assert core.get_branch(project_engine, tree["A"]).estimate is models.Size.M
        children = core.get_branch(project_engine, tree["Root"]).children
        assert children[0].estimate is models.Size.M
        views = {v.id: v.estimate for v in core.list_branches(project_engine)}
        assert views[tree["A"]] is models.Size.M
        nodes = {n.id: n.estimate for n in core.tree_nodes(project_engine)}
        assert nodes[tree["A"]] is models.Size.M

    def test_default_none(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        assert core.get_branch(project_engine, tree["A"]).estimate is None

    def test_clears(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.edit_estimate(project_engine, tree["A"], models.Size.S)

        core.edit_estimate(project_engine, tree["A"], None)

        assert core.get_branch(project_engine, tree["A"]).estimate is None

    def test_undo_restores_previous(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.edit_estimate(project_engine, tree["A"], models.Size.S)
        core.edit_estimate(project_engine, tree["A"], models.Size.XL)

        core.undo(project_engine)
        assert core.get_branch(project_engine, tree["A"]).estimate is models.Size.S
        core.undo(project_engine)
        assert core.get_branch(project_engine, tree["A"]).estimate is None

    def test_refuses_missing(self, project_engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.BranchNotFoundError):
            core.edit_estimate(project_engine, 999, models.Size.S)

    def test_refuses_pruned(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 25))

        with pytest.raises(core.BranchPrunedError):
            core.edit_estimate(project_engine, tree["A"], models.Size.S)
        assert core.get_branch(project_engine, tree["A"]).estimate is None


class TestEditGoal:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.edit_goal(project_engine, tree["A"], "line 1\nline 2")

        assert core.get_branch(project_engine, tree["A"]).goal == "line 1\nline 2"

    def test_allows_empty(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        core.edit_goal(project_engine, tree["A"], "something")

        core.edit_goal(project_engine, tree["A"], "")

        assert core.get_branch(project_engine, tree["A"]).goal == ""

    def test_refuses_missing_goal(self, project_engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.BranchNotFoundError):
            core.edit_goal(project_engine, 999, "X")

    def test_refuses_pruned_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        with pytest.raises(core.BranchPrunedError):
            core.edit_goal(project_engine, tree["A"], "X")
        assert core.get_branch(project_engine, tree["A"]).goal == ""

    def test_refuses_hidden_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        child_id = core.create_branch(project_engine, tree["A"], "A1")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        with pytest.raises(core.BranchPrunedError):
            core.edit_goal(project_engine, child_id, "X")
        assert core.get_branch(project_engine, child_id).goal == ""


_BRANCHES = {"B": "Root", "X": "Root", "c1": "B", "c2": "B", "x1": "X"}
"""Parent of each branch below the trunk "Root", parents first."""
_ROWS = [["c2"], ["x1"], ["c1"], ["B"], ["X"], ["Root"]]


def _plant(
    engine: sqlalchemy.Engine,
    rows: list[list[str]],
    branches: dict[str, str] | None = None,
) -> dict[str, int]:
    """Grow ``branches`` (title -> parent title) under "Root" and set each branch's rank to
    the index of its row in ``rows`` (top row first). Returns title -> id."""
    ids = {"Root": _root_id(engine)}
    for title, parent in (_BRANCHES if branches is None else branches).items():
        ids[title] = core.create_branch(engine, ids[parent], title)
    for index, row in enumerate(rows):
        for title in row:
            _update(engine, title, rank=index)
    return ids


def _rows(engine: sqlalchemy.Engine) -> list[list[str]]:
    """Visible branches as rows, top first, titles sorted within a row."""
    rows: dict[int, list[str]] = {}
    for node in core.tree_nodes(engine):
        rows.setdefault(node.rank, []).append(node.title)
    return [sorted(rows[rank]) for rank in sorted(rows)]


def _all_ranks(engine: sqlalchemy.Engine) -> dict[str, int]:
    return {goal.title: goal.rank for goal in _goals(engine)}


class TestMoveBranch:
    @pytest.mark.parametrize(
        ("branch", "placement", "target", "expected"),
        [
            pytest.param(
                "x1",
                "above",
                "c2",
                [["x1"], ["c2"], ["c1"], ["B"], ["X"], ["Root"]],
                id="above",
            ),
            pytest.param(
                "c2",
                "below",
                "x1",
                [["x1"], ["c2"], ["c1"], ["B"], ["X"], ["Root"]],
                id="below",
            ),
            pytest.param(
                "B",
                "above",
                "c2",
                [["c2"], ["c1"], ["B"], ["x1"], ["X"], ["Root"]],
                id="lift_keeps_order",
            ),
            pytest.param(
                "X",
                "above",
                "c2",
                [["x1"], ["X"], ["c2"], ["c1"], ["B"], ["Root"]],
                id="to_top",
            ),
            pytest.param(
                "x1",
                "below",
                "c1",
                [["c2"], ["c1"], ["x1"], ["B"], ["X"], ["Root"]],
                id="target_next_to_own_row",
            ),
            pytest.param(
                "c2",
                "below",
                "c1",
                [["x1"], ["c1"], ["c2"], ["B"], ["X"], ["Root"]],
                id="below_sibling",
            ),
        ],
    )
    def test_happy_path(
        self,
        project_engine: sqlalchemy.Engine,
        branch: str,
        placement: str,
        target: str,
        expected: list[list[str]],
    ) -> None:
        ids = _plant(project_engine, _ROWS)

        result = core.move_branch(
            project_engine, ids[branch], core.Placement(placement), ids[target]
        )

        assert _rows(project_engine) == expected
        assert result.message is None

    def test_lift_grandchild(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["c2"], ["x1"], ["g"], ["c1"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "g": "c1"},
        )

        core.move_branch(project_engine, ids["B"], core.Placement.ABOVE, ids["c2"])

        assert _rows(project_engine) == [
            ["c2"],
            ["g"],
            ["c1"],
            ["B"],
            ["x1"],
            ["X"],
            ["Root"],
        ]

    def test_lift_keeps_interleaving(self, project_engine: sqlalchemy.Engine) -> None:
        # x1 sits between B's children; moving B up past y lifts nothing
        ids = _plant(
            project_engine,
            [["c2"], ["x1"], ["c1"], ["y"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "y": "X"},
        )

        core.move_branch(project_engine, ids["B"], core.Placement.ABOVE, ids["y"])

        assert _rows(project_engine) == [
            ["c2"],
            ["x1"],
            ["c1"],
            ["B"],
            ["y"],
            ["X"],
            ["Root"],
        ]

    def test_parent_moving_down_leaves_children(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, [["c2"], ["c1"], ["B"], ["x1"], ["X"], ["Root"]])

        core.move_branch(project_engine, ids["B"], core.Placement.BELOW, ids["x1"])

        assert _rows(project_engine) == [["c2"], ["c1"], ["x1"], ["B"], ["X"], ["Root"]]

    @pytest.mark.parametrize(
        ("placement", "target"),
        [
            pytest.param("below", "B", id="below_parent"),
        ],
    )
    def test_parent_clamp(
        self, project_engine: sqlalchemy.Engine, placement: str, target: str
    ) -> None:
        ids = _plant(project_engine, [["c1"], ["c2"], ["x1"], ["B"], ["X"], ["Root"]])

        result = core.move_branch(
            project_engine, ids["c1"], core.Placement(placement), ids[target]
        )

        assert _rows(project_engine) == [["c2"], ["x1"], ["c1"], ["B"], ["X"], ["Root"]]
        assert result.message == f"placed directly above parent #{ids['B']}"

    def test_done_clamp(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["d1"], ["t"], ["d2"], ["c2"], ["x1"], ["c1"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "d1": "Root", "d2": "Root", "t": "Root"},
        )
        _update(project_engine, "d1", status=models.Status.DONE)
        _update(project_engine, "d2", status=models.Status.DONE)

        result = core.move_branch(
            project_engine, ids["c1"], core.Placement.ABOVE, ids["t"]
        )

        assert _rows(project_engine) == [
            ["d1"],
            ["t"],
            ["d2"],
            ["c1"],
            ["c2"],
            ["x1"],
            ["B"],
            ["X"],
            ["Root"],
        ]
        assert result.message == "placed directly below the done branches"

    def test_done_ranks_untouched(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["d1", "d2"], ["d3"], ["c2"], ["x1"], ["c1"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "d1": "Root", "d2": "Root", "d3": "Root"},
        )
        for title in ("d1", "d2", "d3"):
            _update(project_engine, title, status=models.Status.DONE)

        core.move_branch(project_engine, ids["X"], core.Placement.ABOVE, ids["c2"])

        assert _rows(project_engine)[:2] == [["d1", "d2"], ["d3"]]

    def test_doing_branch_moves(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "c2", status=models.Status.DOING)

        core.move_branch(project_engine, ids["c2"], core.Placement.BELOW, ids["x1"])

        assert _rows(project_engine) == [["x1"], ["c2"], ["c1"], ["B"], ["X"], ["Root"]]

    def test_hidden_branches_untouched(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "X", pruned_at=datetime.datetime(2026, 11, 23))
        before = _all_ranks(project_engine)

        core.move_branch(project_engine, ids["B"], core.Placement.ABOVE, ids["c2"])

        after = _all_ranks(project_engine)
        assert (after["X"], after["x1"]) == (before["X"], before["x1"])
        assert _rows(project_engine) == [["c2"], ["c1"], ["B"], ["Root"]]

    def test_no_change_is_fine(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)

        result = core.move_branch(
            project_engine, ids["x1"], core.Placement.BELOW, ids["c2"]
        )

        assert _rows(project_engine) == _ROWS
        assert result.message is None

    @pytest.mark.parametrize(
        ("branch", "target", "error"),
        [
            pytest.param("missing", "c2", core.BranchNotFoundError, id="missing"),
            pytest.param(
                "c1", "missing", core.BranchNotFoundError, id="missing_target"
            ),
            pytest.param("P", "c2", core.BranchPrunedError, id="pruned"),
            pytest.param("c1", "P", core.BranchPrunedError, id="pruned_target"),
            pytest.param("h", "c2", core.BranchPrunedError, id="hidden"),
            pytest.param("c1", "h", core.BranchPrunedError, id="hidden_target"),
            pytest.param("d", "c2", core.DoneBranchMoveError, id="done"),
            pytest.param("c1", "d", core.DoneBranchMoveError, id="done_target"),
            pytest.param("Root", "c2", core.TrunkMoveError, id="trunk"),
            pytest.param("c1", "c1", core.SameBranchMoveError, id="same"),
        ],
    )
    def test_refusals(
        self,
        project_engine: sqlalchemy.Engine,
        branch: str,
        target: str,
        error: type[Exception],
    ) -> None:
        ids = _plant(
            project_engine,
            [["d"], ["h"], ["c2"], ["x1"], ["c1"], ["B"], ["X", "P"], ["Root"]],
            {**_BRANCHES, "d": "Root", "P": "Root", "h": "P"},
        )
        _update(project_engine, "d", status=models.Status.DONE)
        _update(project_engine, "P", pruned_at=datetime.datetime(2026, 11, 23))
        ids["missing"] = 999
        before = _all_ranks(project_engine)

        with pytest.raises(error):
            core.move_branch(
                project_engine, ids[branch], core.Placement.ABOVE, ids[target]
            )
        assert _all_ranks(project_engine) == before


DOING = models.Status.DOING
DONE = models.Status.DONE
TODO = models.Status.TODO


def _statuses(engine: sqlalchemy.Engine) -> dict[str, models.Status]:
    return {goal.title: goal.status for goal in _goals(engine)}


def _set_statuses(
    engine: sqlalchemy.Engine, status: models.Status, *titles: str
) -> None:
    for title in titles:
        _update(engine, title, status=status)


class TestMoveSiblingRule:
    """``_ROWS``: c2, x1, c1, B, X, Root (B: c1, c2; X: x1)."""

    def test_todo_not_moved_above_doing_sibling(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "c2", "B", "Root")

        result = core.move_branch(
            project_engine, ids["c1"], core.Placement.ABOVE, ids["c2"]
        )

        assert result.message == f"placed directly below doing sibling #{ids['c2']}"
        assert _rows(project_engine) == [["c2"], ["c1"], ["x1"], ["B"], ["X"], ["Root"]]

    def test_doing_not_moved_below_todo_sibling(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "c2", "B", "Root")

        result = core.move_branch(
            project_engine, ids["c2"], core.Placement.BELOW, ids["c1"]
        )

        assert result.message == f"placed directly above todo sibling #{ids['c1']}"
        assert _rows(project_engine) == [["x1"], ["c2"], ["c1"], ["B"], ["X"], ["Root"]]

    def test_move_among_doing_siblings_free(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "c1", "c2", "B", "Root")

        result = core.move_branch(
            project_engine, ids["c2"], core.Placement.BELOW, ids["c1"]
        )

        assert result.message is None
        assert _rows(project_engine) == [["x1"], ["c1"], ["c2"], ["B"], ["X"], ["Root"]]


class TestMoveBlockSiblingRule:
    def test_parent_clamp_keeps_todo_below_doing_sibling(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["A"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A"},
        )
        _set_statuses(project_engine, DOING, "A", "Root")

        result = core.move_branches(
            project_engine, [ids["B"], ids["C"]], core.Placement.BELOW, ids["A"]
        )

        assert _rows(project_engine) == [["C"], ["A"], ["B"], ["Root"]]
        assert result.message == "placed to keep doing branches above todo siblings"

    def test_doing_in_block_goes_above_todo_sibling_outside(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["D"], ["T"], ["P"], ["Root"]],
            {"P": "Root", "D": "P", "T": "P"},
        )
        _set_statuses(project_engine, DOING, "P", "D", "Root")

        result = core.move_branches(
            project_engine, [ids["P"], ids["D"]], core.Placement.ABOVE, ids["Root"]
        )

        assert _rows(project_engine) == [["D"], ["T"], ["P"], ["Root"]]
        assert result.message == "placed to keep doing branches above todo siblings"


class TestMoveBranchWithDescendants:
    def _move_a_below_b(self, engine: sqlalchemy.Engine, ids: dict[str, int]) -> None:
        core.move_branch(
            engine, ids["A"], core.Placement.BELOW, ids["B"], with_descendants=True
        )

    def test_moves_block(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["A"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A"},
        )

        self._move_a_below_b(project_engine, ids)

        assert _rows(project_engine) == [["B"], ["C"], ["A"], ["Root"]]

    def test_without_flag_children_stay(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["A"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A"},
        )

        core.move_branch(project_engine, ids["A"], core.Placement.BELOW, ids["B"])

        assert _rows(project_engine) == [["C"], ["B"], ["A"], ["Root"]]

    def test_keeps_order(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["E"], ["D"], ["F"], ["X"], ["C"], ["A"], ["B"], ["Root"]],
            {
                "A": "Root",
                "B": "Root",
                "X": "Root",
                "C": "A",
                "D": "C",
                "F": "C",
                "E": "D",
            },
        )

        self._move_a_below_b(project_engine, ids)

        assert _rows(project_engine) == [
            ["X"],
            ["B"],
            ["E"],
            ["D"],
            ["F"],
            ["C"],
            ["A"],
            ["Root"],
        ]

    def test_leaves_done_descendant(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["D"], ["A"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A", "D": "A"},
        )
        _update(project_engine, "C", status=models.Status.DONE)

        self._move_a_below_b(project_engine, ids)

        assert _rows(project_engine) == [["C"], ["B"], ["D"], ["A"], ["Root"]]


class TestMoveBranches:
    def test_block_keeps_order_as_one_run(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["X"], ["A"], ["Y"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "X": "Root", "Y": "Root"},
        )

        result = core.move_branches(
            project_engine, [ids["B"], ids["A"]], core.Placement.BELOW, ids["X"]
        )

        assert _rows(project_engine) == [["X"], ["A"], ["B"], ["Y"], ["Root"]]
        assert result.message is None

    def test_shared_row_stays_shared(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["A", "B"], ["X"], ["Root"]],
            {"A": "Root", "B": "Root", "X": "Root"},
        )

        core.move_branches(
            project_engine, [ids["A"], ids["B"]], core.Placement.BELOW, ids["X"]
        )

        assert _rows(project_engine) == [["X"], ["A", "B"], ["Root"]]

    def test_clamped_above_lowest_outside_parent(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["A"], ["X"], ["B"], ["P"], ["Y"], ["Root"]],
            {"P": "Root", "X": "Root", "B": "Root", "Y": "Root", "A": "P"},
        )

        result = core.move_branches(
            project_engine, [ids["A"], ids["B"]], core.Placement.ABOVE, ids["Y"]
        )

        assert _rows(project_engine) == [["X"], ["A"], ["B"], ["P"], ["Y"], ["Root"]]
        assert result.message == f"placed directly above parent #{ids['P']}"

    def test_selected_descendant_stays_in_block(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["X"], ["A"], ["Y"], ["Root"]],
            {"A": "Root", "X": "Root", "Y": "Root", "C": "A"},
        )

        core.move_branches(
            project_engine, [ids["A"], ids["C"]], core.Placement.BELOW, ids["Y"]
        )

        assert _rows(project_engine) == [["X"], ["Y"], ["C"], ["A"], ["Root"]]

    def test_branch_between_selected_moves_along(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["D"], ["C"], ["X"], ["A"], ["Y"], ["Root"]],
            {"A": "Root", "X": "Root", "Y": "Root", "C": "A", "D": "C"},
        )

        core.move_branches(
            project_engine, [ids["A"], ids["D"]], core.Placement.BELOW, ids["Y"]
        )

        assert _rows(project_engine) == [["X"], ["Y"], ["D"], ["C"], ["A"], ["Root"]]

    def test_target_in_selection_refused(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["A"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root"},
        )

        with pytest.raises(core.SameBranchMoveError):
            core.move_branches(
                project_engine, [ids["A"], ids["B"]], core.Placement.BELOW, ids["B"]
            )

        assert _rows(project_engine) == [["A"], ["B"], ["Root"]]

    def test_one_undo_step(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["X"], ["A"], ["Y"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "X": "Root", "Y": "Root"},
        )

        core.move_branches(
            project_engine, [ids["A"], ids["B"]], core.Placement.ABOVE, ids["X"]
        )
        core.undo(project_engine)

        assert _rows(project_engine) == [["X"], ["A"], ["Y"], ["B"], ["Root"]]


class TestStatusChange:
    def test_token_is_stable(self) -> None:
        change = core.StatusChange(3, DOING, (3,), (1, 2), (7,))

        token = change.token

        assert token == core.StatusChange(3, DOING, (3,), (1, 2), (7,)).token
        assert len(token) == 8
        assert token != core.StatusChange(3, DOING, (3,), (1, 2), (9,)).token

    def test_summary(self) -> None:
        assert (
            core.StatusChange(3, DOING, (2, 3), (1, 2), (7, 9)).summary
            == "#2, #3 move above their todo siblings; #1, #2 now doing;"
            " #7, #9 back to todo"
        )
        assert (
            core.StatusChange(3, DOING, (3,), (), ()).summary
            == "#3 moves above its todo siblings"
        )
        assert (
            core.StatusChange(3, DONE, (3,), (), ()).summary
            == "#3 moves below the done branches"
        )
        assert core.StatusChange(3, TODO, (3,), (), ()).summary == "#3 moves"

    @pytest.mark.parametrize(
        ("change", "expected"),
        [
            pytest.param(core.StatusChange(3, DOING, (3,), (), ()), True, id="moves"),
            pytest.param(core.StatusChange(3, DOING, (), (), (7,)), True, id="demotes"),
            pytest.param(
                core.StatusChange(3, DOING, (), (1,), ()), False, id="neither"
            ),
            pytest.param(
                core.StatusChange(3, TODO, (3,), (), ()), False, id="todo_moves"
            ),
        ],
    )
    def test_needs_confirm(self, change: core.StatusChange, expected: bool) -> None:
        assert change.needs_confirm is expected


class TestSetStatus:
    """``_ROWS``: c2, x1, c1, B, X, Root (B: c1, c2; X: x1)."""

    def test_happy_path(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        with pytest.raises(core.ConfirmationNeededError) as error:
            core.set_status(project_engine, ids["x1"], DOING)
        assert error.value.change == core.StatusChange(
            ids["x1"], DOING, (ids["X"],), tuple(sorted((ids["X"], ids["Root"]))), ()
        )
        assert _rows(project_engine) == _ROWS

        core.set_status(
            project_engine, ids["x1"], DOING, confirmed=error.value.change.token
        )

        assert _rows(project_engine) == [["c2"], ["x1"], ["c1"], ["X"], ["B"], ["Root"]]
        statuses = _statuses(project_engine)
        assert [statuses[t] for t in ("x1", "X", "Root", "c2", "B")] == [
            DOING,
            DOING,
            DOING,
            TODO,
            TODO,
        ]

    def test_already_top_no_confirm(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)

        change = core.set_status(project_engine, ids["c2"], DOING)

        assert change == core.StatusChange(
            ids["c2"], DOING, (), tuple(sorted((ids["B"], ids["Root"]))), ()
        )
        assert _rows(project_engine) == _ROWS
        assert _statuses(project_engine)["c2"] is DOING

    def test_own_descendants_above_count_as_top(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        rows = [["c2"], ["c1"], ["B"], ["x1"], ["X"], ["Root"]]
        ids = _plant(project_engine, rows)

        change = core.set_status(project_engine, ids["B"], DOING)

        assert change.moved == ()
        assert _rows(project_engine) == rows

    def test_keeps_other_doing(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "c2", "B", "Root")

        change = core.set_status(project_engine, ids["x1"], DOING)

        assert change == core.StatusChange(ids["x1"], DOING, (), (ids["X"],), ())
        statuses = _statuses(project_engine)
        assert [statuses[t] for t in ("Root", "X", "x1", "B", "c2")] == [DOING] * 5
        assert _rows(project_engine) == _ROWS

    def test_doing_moves_above_todo_siblings_only(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "B", "Root")
        with pytest.raises(core.ConfirmationNeededError) as error:
            core.set_status(project_engine, ids["c1"], DOING)
        assert error.value.change.moved == (ids["c1"],)

        core.set_status(
            project_engine, ids["c1"], DOING, confirmed=error.value.change.token
        )

        assert _rows(project_engine) == [["c1"], ["c2"], ["x1"], ["B"], ["X"], ["Root"]]

    def test_doing_not_moved_below_unrelated_todo(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        rows = [["x1"], ["c2"], ["c1"], ["B"], ["X"], ["Root"]]
        ids = _plant(project_engine, rows)

        change = core.set_status(project_engine, ids["c2"], DOING)

        assert change.moved == ()
        assert _rows(project_engine) == rows

    def test_doing_lifts_promoted_ancestors(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, [["c2"], ["c1"], ["B"], ["x1"], ["X"], ["Root"]])
        with pytest.raises(core.ConfirmationNeededError) as error:
            core.set_status(project_engine, ids["x1"], DOING)
        assert error.value.change.moved == (ids["X"],)

        core.set_status(
            project_engine, ids["x1"], DOING, confirmed=error.value.change.token
        )

        assert _rows(project_engine) == [["c2"], ["c1"], ["x1"], ["X"], ["B"], ["Root"]]

    def test_reopen_todo_below_doing_sibling(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, [["d1"], *_ROWS], {**_BRANCHES, "d1": "B"})
        _set_statuses(project_engine, DONE, "d1")
        _set_statuses(project_engine, DOING, "c2", "B", "Root")

        change = core.set_status(project_engine, ids["d1"], TODO)

        assert change.moved == (ids["d1"],)
        assert _rows(project_engine) == [["c2"], ["d1"], *_ROWS[1:]]

    def test_doing_to_todo_below_doing_sibling(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "c1", "c2", "B", "Root")

        change = core.set_status(project_engine, ids["c2"], TODO)

        assert change == core.StatusChange(ids["c2"], TODO, (ids["c2"],), (), ())
        assert _rows(project_engine) == [["x1"], ["c1"], ["c2"], ["B"], ["X"], ["Root"]]

    def test_keeps_own_subtree_doing(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "c2")

        change = core.set_status(project_engine, ids["B"], DOING)

        assert change.demoted == ()
        assert _statuses(project_engine)["c2"] is DOING

    def test_stale_token(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)

        with pytest.raises(core.ConfirmationNeededError):
            core.set_status(project_engine, ids["x1"], DOING, confirmed="00000000")
        assert _rows(project_engine) == _ROWS
        assert set(_statuses(project_engine).values()) == {TODO}

    def test_done_already_in_place(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)

        change = core.set_status(project_engine, ids["c2"], DONE)

        assert change.moved == ()
        assert _rows(project_engine) == _ROWS

    def test_done_refuses_open_children(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, _ROWS)

        with pytest.raises(core.OpenChildrenError) as error:
            core.set_status(project_engine, ids["B"], DONE)
        assert (
            str(error.value)
            == f"branch {ids['B']} has open sub-branches #{ids['c1']}, #{ids['c2']}"
        )
        assert _statuses(project_engine)["B"] is TODO

    def test_reopen(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["d1"], ["d2"], *_ROWS],
            {**_BRANCHES, "d1": "Root", "d2": "Root"},
        )
        _set_statuses(project_engine, DONE, "d1", "d2")

        change = core.set_status(project_engine, ids["d1"], TODO)

        assert change == core.StatusChange(ids["d1"], TODO, (ids["d1"],), (), ())
        assert _rows(project_engine) == [["d2"], ["d1"], *_ROWS]
        assert _statuses(project_engine)["d1"] is TODO

    def test_reopen_refuses_done_parent(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["dc"], ["d"], *_ROWS],
            {**_BRANCHES, "d": "Root", "dc": "d"},
        )
        _set_statuses(project_engine, DONE, "d", "dc")

        with pytest.raises(core.BranchDoneError):
            core.set_status(project_engine, ids["dc"], TODO)
        assert _statuses(project_engine)["dc"] is DONE

    def test_doing_to_todo(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "c2", "B", "Root")

        change = core.set_status(project_engine, ids["B"], TODO)

        assert change == core.StatusChange(ids["B"], TODO, (), (), (ids["c2"],))
        statuses = _statuses(project_engine)
        assert [statuses[t] for t in ("Root", "B", "c2")] == [DOING, TODO, TODO]
        assert _rows(project_engine) == _ROWS

    def test_trunk_never_moves(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, [["d"], *_ROWS], {**_BRANCHES, "d": "Root"})
        _set_statuses(project_engine, DONE, "d")

        change = core.set_status(project_engine, ids["Root"], DOING)

        assert change.moved == ()
        assert _rows(project_engine) == [["d"], *_ROWS]
        with pytest.raises(core.OpenChildrenError):
            core.set_status(project_engine, ids["Root"], DONE)

    def test_pruned_ignored(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "x1")
        _update(project_engine, "x1", pruned_at=datetime.datetime(2026, 11, 23))
        _update(project_engine, "c1", pruned_at=datetime.datetime(2026, 11, 23))

        change = core.set_status(project_engine, ids["c2"], DOING)
        core.set_status(project_engine, ids["c2"], DONE)
        core.set_status(project_engine, ids["B"], DONE)

        assert change.demoted == ()
        assert _statuses(project_engine)["B"] is DONE

    def test_same_status_noop(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)

        change = core.set_status(project_engine, ids["c2"], TODO)

        assert change == core.StatusChange(ids["c2"], TODO, (), (), ())
        assert _rows(project_engine) == _ROWS

    def test_refusals(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "x1", pruned_at=datetime.datetime(2026, 11, 23))

        with pytest.raises(core.BranchNotFoundError):
            core.set_status(project_engine, 999, DONE)
        with pytest.raises(core.BranchPrunedError):
            core.set_status(project_engine, ids["x1"], DONE)


class TestPrune:
    def test_token_is_stable(self) -> None:
        prune = core.Prune(4, (5, 6))

        token = prune.token

        assert token == core.Prune(4, (5, 6)).token
        assert len(token) == 8
        assert token != core.Prune(4, (5,)).token
        assert token != core.Prune(4, (5, 6), (5,)).token

    @pytest.mark.parametrize(
        ("prune", "expected"),
        [
            pytest.param(core.Prune(4, ()), "prunes #4", id="leaf"),
            pytest.param(
                core.Prune(4, (5, 6)),
                "prunes #4 and sub-branches #5, #6",
                id="subtree",
            ),
            pytest.param(
                core.Prune(4, (5, 6), (4, 6)),
                "prunes #4 and sub-branches #5, #6; #4, #6 back to todo",
                id="demotes",
            ),
        ],
    )
    def test_summary(self, prune: core.Prune, expected: str) -> None:
        assert prune.summary == expected


class TestPruneBranch:
    """``_ROWS``: c2, x1, c1, B, X, Root (B: c1, c2; X: x1)."""

    def test_happy_path(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        with pytest.raises(core.PruneConfirmationNeededError) as error:
            core.prune_branch(project_engine, ids["B"])
        expected = core.Prune(ids["B"], tuple(sorted((ids["c1"], ids["c2"]))))
        assert error.value.prune == expected
        assert _rows(project_engine) == _ROWS

        prune = core.prune_branch(
            project_engine, ids["B"], confirmed=error.value.prune.token
        )

        assert prune == expected
        assert _rows(project_engine) == [["x1"], ["X"], ["Root"]]
        pruned = {goal.title for goal in _goals(project_engine) if goal.pruned_at}
        assert pruned == {"B"}

    def test_stale_token_after_new_child(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, _ROWS)
        token = core.Prune(ids["X"], (ids["x1"],)).token
        core.create_branch(project_engine, ids["X"], "x2")

        with pytest.raises(core.PruneConfirmationNeededError):
            core.prune_branch(project_engine, ids["X"], confirmed=token)
        assert "X" in {node.title for node in core.tree_nodes(project_engine)}

    def test_refuses_done_branch(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "c1", status=DONE)

        with pytest.raises(
            core.DonePruneError,
            match=rf"done branches cannot be pruned \(#{ids['c1']}\)",
        ):
            core.prune_branch(
                project_engine, ids["c1"], confirmed=core.Prune(ids["c1"], ()).token
            )

        assert _rows(project_engine) == _ROWS
        assert not any(goal.pruned_at for goal in _goals(project_engine))

    def test_refuses_done_descendant(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "c1", status=DONE)
        _update(project_engine, "c2", status=DONE)
        done = ", ".join(f"#{i}" for i in sorted((ids["c1"], ids["c2"])))

        with pytest.raises(core.DonePruneError) as error:
            core.prune_branch(project_engine, ids["B"])

        assert str(error.value) == f"done branches cannot be pruned ({done})"
        assert not any(goal.pruned_at for goal in _goals(project_engine))

    def test_demotes_doing_subtree(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        for title in ("x1", "X", "Root"):
            _update(project_engine, title, status=DOING)
        with pytest.raises(core.PruneConfirmationNeededError) as error:
            core.prune_branch(project_engine, ids["X"])
        assert error.value.prune == core.Prune(
            ids["X"], (ids["x1"],), tuple(sorted((ids["X"], ids["x1"])))
        )

        core.prune_branch(project_engine, ids["X"], confirmed=error.value.prune.token)

        statuses = _statuses(project_engine)
        assert statuses["X"] == statuses["x1"] == TODO
        assert statuses["Root"] == DOING

    def test_stale_token_after_status_change(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, _ROWS)
        token = core.Prune(ids["X"], (ids["x1"],)).token
        for title in ("x1", "X", "Root"):
            _update(project_engine, title, status=DOING)

        with pytest.raises(core.PruneConfirmationNeededError):
            core.prune_branch(project_engine, ids["X"], confirmed=token)
        assert not any(goal.pruned_at for goal in _goals(project_engine))

    def test_keeps_ranks_and_ancestor_statuses(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "x1", status=DOING)
        _update(project_engine, "X", status=DOING)
        _update(project_engine, "Root", status=DOING)
        statuses = _statuses(project_engine) | {"x1": TODO}
        ranks = _all_ranks(project_engine)

        core.prune_branch(
            project_engine,
            ids["x1"],
            confirmed=core.Prune(ids["x1"], (), (ids["x1"],)).token,
        )

        assert _statuses(project_engine) == statuses
        assert _all_ranks(project_engine) == ranks

    @pytest.mark.parametrize(
        ("title", "error"),
        [
            pytest.param(None, core.BranchNotFoundError, id="missing"),
            pytest.param("Root", core.TrunkPruneError, id="trunk"),
            pytest.param("X", core.BranchPrunedError, id="pruned"),
            pytest.param("x1", core.BranchPrunedError, id="hidden"),
        ],
    )
    def test_refusals(
        self,
        project_engine: sqlalchemy.Engine,
        title: str | None,
        error: type[Exception],
    ) -> None:
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "X", pruned_at=datetime.datetime(2026, 11, 23))
        before = {goal.title: goal.pruned_at for goal in _goals(project_engine)}
        branch_id = 999 if title is None else ids[title]

        with pytest.raises(error):
            core.prune_branch(project_engine, branch_id, confirmed="00000000")
        after = {goal.title: goal.pruned_at for goal in _goals(project_engine)}
        assert after == before


def _parent(engine: sqlalchemy.Engine, title: str) -> str | None:
    by_id = {goal.id: goal for goal in _goals(engine)}
    goal = next(g for g in by_id.values() if g.title == title)
    return None if goal.parent_id is None else by_id[goal.parent_id].title


def _history_count(engine: sqlalchemy.Engine) -> int:
    with sqlalchemy.orm.Session(engine) as session:
        return (
            session.scalar(sqlalchemy.select(sqlalchemy.func.count(models.Change.id)))
            or 0
        )


class TestReparentBranch:
    def test_moves_under_new_parent_directly_above_it(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["A"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A"},
        )

        result = core.reparent_branch(project_engine, ids["C"], ids["B"])

        assert _parent(project_engine, "C") == "B"
        assert _rows(project_engine) == [["A"], ["C"], ["B"], ["Root"]]
        assert result == core.Reparent((ids["C"],), ids["B"], (), ())

    def test_with_descendants_moves_block(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["D"], ["X"], ["A"], ["C"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "X": "Root", "C": "B", "D": "A"},
        )

        core.reparent_branch(project_engine, ids["A"], ids["C"], with_descendants=True)

        assert _rows(project_engine) == [["X"], ["D"], ["A"], ["C"], ["B"], ["Root"]]

    def test_lifts_descendants_above_branch(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["B"], ["E"], ["D"], ["C"], ["A"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A", "D": "C", "E": "D"},
        )

        core.reparent_branch(project_engine, ids["C"], ids["B"])

        assert _rows(project_engine) == [
            ["E"],
            ["D"],
            ["C"],
            ["B"],
            ["A"],
            ["Root"],
        ]

    def test_same_parent_changes_nothing(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["B"], ["A"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A"},
        )
        before = _all_ranks(project_engine)
        changes = _history_count(project_engine)

        result = core.reparent_branch(project_engine, ids["C"], ids["A"])

        assert result == core.Reparent((ids["C"],), ids["A"], (), ())
        assert _all_ranks(project_engine) == before
        assert _history_count(project_engine) == changes

    @pytest.mark.parametrize(
        ("branch", "parent", "setup", "error"),
        [
            pytest.param(999, "B", None, core.BranchNotFoundError, id="no-branch"),
            pytest.param("C", 999, None, core.BranchNotFoundError, id="no-parent"),
            pytest.param("C", "B", "prune-B", core.BranchPrunedError, id="pruned"),
            pytest.param("Root", "A", None, core.TrunkMoveError, id="trunk"),
            pytest.param("C", "C", None, core.ReparentCycleError, id="self"),
            pytest.param("A", "D", None, core.ReparentCycleError, id="descendant"),
            pytest.param("D", "B", "done-D", core.DoneBranchMoveError, id="done"),
            pytest.param("C", "B", "done-B", core.BranchDoneError, id="done-parent"),
        ],
    )
    def test_errors(
        self,
        project_engine: sqlalchemy.Engine,
        branch: str | int,
        parent: str | int,
        setup: str | None,
        error: type[Exception],
    ) -> None:
        ids = _plant(
            project_engine,
            [["D"], ["C"], ["A", "B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A", "D": "C"},
        )
        if setup == "prune-B":
            _update(project_engine, "B", pruned_at=datetime.datetime(2026, 1, 1))
        elif setup == "done-D":
            _set_statuses(project_engine, DONE, "D")
        elif setup == "done-B":
            _set_statuses(project_engine, DONE, "B")
        before = _all_ranks(project_engine)
        parents = {g.title: g.parent_id for g in _goals(project_engine)}

        with pytest.raises(error):
            core.reparent_branch(
                project_engine,
                ids[branch] if isinstance(branch, str) else branch,
                ids[parent] if isinstance(parent, str) else parent,
            )

        assert _all_ranks(project_engine) == before
        assert {g.title: g.parent_id for g in _goals(project_engine)} == parents

    def test_doing_branch_moves_doing_path(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["A", "B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A"},
        )
        _set_statuses(project_engine, DOING, "Root", "A", "C")

        with pytest.raises(core.ReparentConfirmationNeededError) as raised:
            core.reparent_branch(project_engine, ids["C"], ids["B"])
        reparent = raised.value.reparent
        assert (reparent.promoted, reparent.demoted) == ((ids["B"],), (ids["A"],))
        assert _parent(project_engine, "C") == "A"
        assert _statuses(project_engine)["A"] is DOING

        core.reparent_branch(
            project_engine, ids["C"], ids["B"], confirmed=reparent.token
        )

        assert _parent(project_engine, "C") == "B"
        assert _statuses(project_engine) == {
            "Root": DOING,
            "A": TODO,
            "B": DOING,
            "C": DOING,
        }

    def test_reparent_one_of_two_doing_keeps_old_parent(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["C1", "C2"], ["A", "B"], ["Root"]],
            {"A": "Root", "B": "Root", "C1": "A", "C2": "A"},
        )
        _set_statuses(project_engine, DOING, "Root", "A", "C1", "C2")
        with pytest.raises(core.ReparentConfirmationNeededError) as raised:
            core.reparent_branch(project_engine, ids["C1"], ids["B"])
        reparent = raised.value.reparent
        assert (reparent.promoted, reparent.demoted) == ((ids["B"],), ())

        core.reparent_branch(
            project_engine, ids["C1"], ids["B"], confirmed=reparent.token
        )

        assert _statuses(project_engine)["A"] is DOING

    def test_reparented_doing_goes_above_new_todo_siblings(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["R"], ["C"], ["B"], ["A"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A", "R": "B"},
        )
        _set_statuses(project_engine, DOING, "Root", "A", "C")
        with pytest.raises(core.ReparentConfirmationNeededError) as raised:
            core.reparent_branch(project_engine, ids["C"], ids["B"])

        core.reparent_branch(
            project_engine, ids["C"], ids["B"], confirmed=raised.value.reparent.token
        )

        assert _rows(project_engine) == [["C"], ["R"], ["B"], ["A"], ["Root"]]

    def test_reparent_keeps_sibling_rule_for_both_parents(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["A"], ["D"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "D": "Root", "C": "A"},
        )
        _set_statuses(project_engine, DOING, "Root", "A", "C", "D")
        with pytest.raises(core.ReparentConfirmationNeededError) as raised:
            core.reparent_branch(project_engine, ids["C"], ids["B"])

        core.reparent_branch(
            project_engine, ids["C"], ids["B"], confirmed=raised.value.reparent.token
        )

        assert _rows(project_engine) == [["C"], ["B"], ["D"], ["A"], ["Root"]]

    def test_shared_ancestor_stays_doing(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["X", "Y"], ["A"], ["Root"]],
            {"A": "Root", "X": "A", "Y": "A", "C": "X"},
        )
        _set_statuses(project_engine, DOING, "Root", "A", "X", "C")

        with pytest.raises(core.ReparentConfirmationNeededError) as raised:
            core.reparent_branch(project_engine, ids["C"], ids["Y"])
        reparent = raised.value.reparent
        assert (reparent.promoted, reparent.demoted) == ((ids["Y"],), (ids["X"],))

        core.reparent_branch(
            project_engine, ids["C"], ids["Y"], confirmed=reparent.token
        )

        assert _statuses(project_engine) == {
            "Root": DOING,
            "A": DOING,
            "X": TODO,
            "Y": DOING,
            "C": DOING,
        }

    def test_todo_branch_needs_no_token(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["A", "B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A"},
        )
        _set_statuses(project_engine, DOING, "Root", "B")
        before = _statuses(project_engine)

        core.reparent_branch(project_engine, ids["C"], ids["B"])

        assert _parent(project_engine, "C") == "B"
        assert _statuses(project_engine) == before

    def test_stale_token_rejected(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["A", "B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A"},
        )
        _set_statuses(project_engine, DOING, "Root", "A", "C")
        with pytest.raises(core.ReparentConfirmationNeededError) as raised:
            core.reparent_branch(project_engine, ids["C"], ids["B"])
        _set_statuses(project_engine, DOING, "B")

        with pytest.raises(core.ReparentConfirmationNeededError):
            core.reparent_branch(
                project_engine,
                ids["C"],
                ids["B"],
                confirmed=raised.value.reparent.token,
            )

        assert _parent(project_engine, "C") == "A"

    def test_undo_restores(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["A"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A"},
        )
        before = _all_ranks(project_engine)

        core.reparent_branch(project_engine, ids["C"], ids["B"])
        core.undo(project_engine)

        assert _parent(project_engine, "C") == "A"
        assert _all_ranks(project_engine) == before


class TestReparentBranches:
    def test_all_keep_order(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["T"], ["A"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "T": "Root"},
        )

        result = core.reparent_branches(project_engine, [ids["B"], ids["A"]], ids["T"])

        assert (_parent(project_engine, "A"), _parent(project_engine, "B")) == (
            "T",
            "T",
        )
        assert _rows(project_engine) == [["A"], ["B"], ["T"], ["Root"]]
        assert result == core.Reparent(
            tuple(sorted((ids["A"], ids["B"]))), ids["T"], (), ()
        )

    def test_skips_selected_descendant(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["T"], ["A"], ["Root"]],
            {"A": "Root", "T": "Root", "C": "A"},
        )

        core.reparent_branches(project_engine, [ids["A"], ids["C"]], ids["T"])

        assert (_parent(project_engine, "A"), _parent(project_engine, "C")) == (
            "T",
            "A",
        )
        assert _rows(project_engine) == [["C"], ["A"], ["T"], ["Root"]]

    def test_combined_confirm(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["X"], ["A", "B"], ["Root"]],
            {"A": "Root", "B": "Root", "X": "Root", "C": "A"},
        )
        _set_statuses(project_engine, DOING, "Root", "A", "C")

        with pytest.raises(core.ReparentConfirmationNeededError) as raised:
            core.reparent_branches(project_engine, [ids["C"], ids["X"]], ids["B"])
        reparent = raised.value.reparent
        assert (reparent.promoted, reparent.demoted) == ((ids["B"],), (ids["A"],))
        assert reparent.summary.startswith(
            f"#{min(ids['C'], ids['X'])}, #{max(ids['C'], ids['X'])} now under"
        )
        assert _parent(project_engine, "X") == "Root"

        core.reparent_branches(
            project_engine,
            [ids["C"], ids["X"]],
            ids["B"],
            confirmed=reparent.token,
        )

        assert (_parent(project_engine, "C"), _parent(project_engine, "X")) == (
            "B",
            "B",
        )
        assert _statuses(project_engine)["A"] is TODO

    def test_cycle_refused_for_any(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["C"], ["A"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "C": "A"},
        )

        with pytest.raises(core.ReparentCycleError):
            core.reparent_branches(project_engine, [ids["B"], ids["A"]], ids["C"])

        assert _parent(project_engine, "B") == "Root"

    def test_one_undo_step(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(
            project_engine,
            [["T"], ["A"], ["B"], ["Root"]],
            {"A": "Root", "B": "Root", "T": "Root"},
        )
        before = _all_ranks(project_engine)

        core.reparent_branches(project_engine, [ids["A"], ids["B"]], ids["T"])
        core.undo(project_engine)

        assert (_parent(project_engine, "A"), _parent(project_engine, "B")) == (
            "Root",
            "Root",
        )
        assert _all_ranks(project_engine) == before


def _prune(engine: sqlalchemy.Engine, title: str, minute: int) -> None:
    """Prune ``title`` (any statuses below it must be to-do) at 2026-01-01 00:``minute``."""
    branch_id = next(goal.id for goal in _goals(engine) if goal.title == title)
    with pytest.raises(core.PruneConfirmationNeededError) as error:
        core.prune_branch(engine, branch_id)
    core.prune_branch(engine, branch_id, confirmed=error.value.prune.token)
    _update(engine, title, pruned_at=datetime.datetime(2026, 1, 1, 0, minute))


def _entries(engine: sqlalchemy.Engine) -> list[tuple[str, list[object]]]:
    """The compost as (title, children) pairs, recursively."""

    def node(entry: core.CompostNode) -> tuple[str, list[object]]:
        return entry.branch.title, [node(child) for child in entry.children]

    return [node(entry) for entry in core.compost(engine)]


class TestCompost:
    """``_ROWS``: c2, x1, c1, B, X, Root (B: c1, c2; X: x1)."""

    def test_empty(self, project_engine: sqlalchemy.Engine) -> None:
        _plant(project_engine, _ROWS)

        assert core.compost(project_engine) == []

    def test_newest_first_with_sub_branches(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        _plant(project_engine, _ROWS)
        _prune(project_engine, "X", 1)
        _prune(project_engine, "B", 2)

        assert _entries(project_engine) == [
            ("B", [("c2", []), ("c1", [])]),
            ("X", [("x1", [])]),
        ]

    def test_same_time_newest_id_first(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _prune(project_engine, "X", 1)
        _prune(project_engine, "B", 1)

        listed = [entry.branch.id for entry in core.compost(project_engine)]

        assert listed == sorted((ids["B"], ids["X"]), reverse=True)

    def test_nested_prune_is_own_entry(self, project_engine: sqlalchemy.Engine) -> None:
        _plant(project_engine, _ROWS)
        _prune(project_engine, "c1", 1)
        _prune(project_engine, "B", 2)

        assert _entries(project_engine) == [("B", [("c2", [])]), ("c1", [])]


class TestRestoreBranch:
    """``_ROWS``: c2, x1, c1, B, X, Root (B: c1, c2; X: x1)."""

    def test_happy_path(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _prune(project_engine, "B", 1)

        core.restore_branch(project_engine, ids["B"], ids["X"])

        assert _rows(project_engine) == [
            ["x1"],
            ["c2"],
            ["c1"],
            ["B"],
            ["X"],
            ["Root"],
        ]
        parents = {goal.title: goal.parent_id for goal in _goals(project_engine)}
        assert parents["B"] == ids["X"]
        assert core.compost(project_engine) == []

    def test_restores_sub_branch(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _prune(project_engine, "B", 1)

        core.restore_branch(project_engine, ids["c1"], ids["X"])

        assert _rows(project_engine) == [["x1"], ["c1"], ["X"], ["Root"]]
        assert _entries(project_engine) == [("B", [("c2", [])])]

    def test_nested_inner_stays(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _prune(project_engine, "c1", 1)
        _prune(project_engine, "B", 2)

        core.restore_branch(project_engine, ids["B"], ids["X"])

        assert _entries(project_engine) == [("c1", [])]
        assert "c2" in {node.title for node in core.tree_nodes(project_engine)}

    def test_keeps_statuses(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _prune(project_engine, "B", 1)
        for title in ("x1", "X", "Root"):
            _update(project_engine, title, status=DOING)
        statuses = _statuses(project_engine)

        core.restore_branch(project_engine, ids["B"], ids["X"])

        assert _statuses(project_engine) == statuses

    def test_undo(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _prune(project_engine, "B", 1)
        core.restore_branch(project_engine, ids["B"], ids["X"])

        step = core.undo(project_engine)

        assert step.label == f"restore #{ids['B']} → #{ids['X']}"
        assert _entries(project_engine) == [("B", [("c2", []), ("c1", [])])]

    @pytest.mark.parametrize(
        ("branch", "parent", "error"),
        [
            pytest.param("missing", "X", core.BranchNotFoundError, id="missing"),
            pytest.param("B", "missing", core.BranchNotFoundError, id="missing-parent"),
            pytest.param("x1", "Root", core.NotInCompostError, id="in-tree"),
            pytest.param("B", "c2", core.BranchPrunedError, id="hidden-parent"),
            pytest.param("B", "x1", core.BranchDoneError, id="done-parent"),
        ],
    )
    def test_refusals(
        self,
        project_engine: sqlalchemy.Engine,
        branch: str,
        parent: str,
        error: type[Exception],
    ) -> None:
        ids = _plant(project_engine, _ROWS) | {"missing": 99}
        _prune(project_engine, "B", 1)
        _update(project_engine, "x1", status=DONE)
        before = _all_ranks(project_engine), _entries(project_engine)

        with pytest.raises(error):
            core.restore_branch(project_engine, ids[branch], ids[parent])

        assert (_all_ranks(project_engine), _entries(project_engine)) == before

    def test_not_in_compost_message(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)

        with pytest.raises(core.NotInCompostError) as error:
            core.restore_branch(project_engine, ids["x1"], ids["Root"])

        assert str(error.value) == f"branch {ids['x1']} is not in the compost"


class TestCompostLayoutNodes:
    """``_ROWS``: c2, x1, c1, B, X, Root (B: c1, c2; X: x1)."""

    def test_happy_path(self, project_engine: sqlalchemy.Engine) -> None:
        ids = _plant(project_engine, _ROWS)
        _prune(project_engine, "B", 1)
        [entry] = core.compost(project_engine)

        nodes = core.compost_layout_nodes(entry)

        assert [(n.title, n.parent_id, n.rank) for n in nodes] == [
            ("B", ids["Root"], 3),
            ("c2", ids["B"], 0),
            ("c1", ids["B"], 2),
        ]

    def test_leaves_out_nested_entry(self, project_engine: sqlalchemy.Engine) -> None:
        _plant(project_engine, _ROWS)
        _prune(project_engine, "c1", 1)
        _prune(project_engine, "B", 2)
        entry = core.compost(project_engine)[0]

        nodes = core.compost_layout_nodes(entry)

        assert [n.title for n in nodes] == ["B", "c2"]


@pytest.fixture
def tree_engine(database: pathlib.Path) -> sqlalchemy.Engine:
    """Root (1) with A (2) and B (3) under it, and C (4) under A."""
    return core.open_project(database.parent.parent)


def _set_status(
    engine: sqlalchemy.Engine,
    branch_id: int,
    status: models.Status,
    session_id: str | None = None,
) -> None:
    try:
        core.set_status(engine, branch_id, status, session_id=session_id)
    except core.ConfirmationNeededError as error:
        core.set_status(
            engine,
            branch_id,
            status,
            confirmed=error.change.token,
            session_id=session_id,
        )


class TestSessionClaim:
    def test_doing_claims_branch(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")

        assert core.get_branch(tree_engine, 4).session_id == "s1"
        assert core.get_branch(tree_engine, 2).session_id is None

    def test_without_session_claims_nothing(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 4, DOING)

        assert core.get_branch(tree_engine, 4).session_id is None

    def test_other_session_refused(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        _set_status(tree_engine, 4, TODO)

        with pytest.raises(core.BranchClaimedError, match="claude --resume s1"):
            core.set_status(tree_engine, 4, DOING, session_id="s2")

    def test_second_branch_refused(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")

        with pytest.raises(core.SessionBusyError, match="#4"):
            core.set_status(tree_engine, 3, DOING, session_id="s1")
        assert core.get_branch(tree_engine, 3).status is TODO

    def test_claim_kept_after_done(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        _set_status(tree_engine, 4, DONE)

        assert core.get_branch(tree_engine, 4).session_id == "s1"

    def test_reopen_own_branch(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        _set_status(tree_engine, 4, DONE)

        _set_status(tree_engine, 4, DOING, session_id="s1")

        assert core.get_branch(tree_engine, 4).status is DOING

    def test_claims_doing_branch_without_session(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 4, DOING)

        _set_status(tree_engine, 4, DOING, session_id="s1")

        assert core.get_branch(tree_engine, 4).session_id == "s1"

    def test_undo_removes_claim(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")

        core.undo(tree_engine)

        assert core.get_branch(tree_engine, 4).session_id is None
        _set_status(tree_engine, 3, DOING, session_id="s1")
        assert core.get_branch(tree_engine, 3).session_id == "s1"

    def test_redo_restores_claim(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        core.undo(tree_engine)

        core.redo(tree_engine)

        assert core.get_branch(tree_engine, 4).session_id == "s1"


def _spans(engine: sqlalchemy.Engine) -> list[models.WorkSpan]:
    with sqlalchemy.orm.Session(engine, expire_on_commit=False) as session:
        return list(
            session.scalars(
                sqlalchemy.select(models.WorkSpan).order_by(models.WorkSpan.id)
            )
        )


def _backdate_spans(engine: sqlalchemy.Engine, hours: int) -> None:
    with sqlalchemy.orm.Session(engine) as session:
        for span in session.scalars(sqlalchemy.select(models.WorkSpan)):
            span.started_at -= datetime.timedelta(hours=hours)
        session.commit()


class TestTurns:
    def test_start_opens_span_on_claimed(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")

        core.start_turn(tree_engine, "s1")

        [span] = _spans(tree_engine)
        assert (span.branch_id, span.session_id, span.ended_at) == (4, "s1", None)

    def test_start_without_focus_records_nothing(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        core.start_turn(tree_engine, "s1")

        assert _spans(tree_engine) == []

    def test_end_closes_span(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        core.start_turn(tree_engine, "s1")

        core.end_turn(tree_engine, "s1")

        [span] = _spans(tree_engine)
        assert span.ended_at is not None
        assert span.ended_at >= span.started_at

    def test_start_drops_leftover_open_span(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        core.start_turn(tree_engine, "s1")

        core.start_turn(tree_engine, "s1")

        [span] = _spans(tree_engine)
        assert span.ended_at is None

    def test_end_only_closes_own_session(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        _set_status(tree_engine, 3, DOING, session_id="s2")
        core.start_turn(tree_engine, "s1")
        core.start_turn(tree_engine, "s2")

        core.end_turn(tree_engine, "s1")

        ended = {s.session_id: s.ended_at for s in _spans(tree_engine)}
        assert ended["s1"] is not None
        assert ended["s2"] is None

    def test_unclaimed_session_records_nothing(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 4, DOING)
        _set_status(tree_engine, 3, DOING)

        core.start_turn(tree_engine, "s1")

        assert _spans(tree_engine) == []

    def test_finished_turn_counts_all_its_segments(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        core.start_turn(tree_engine, "s1")
        _backdate_spans(tree_engine, 1)
        _set_status(tree_engine, 4, DONE)

        core.end_turn(tree_engine, "s1")

        assert core.get_branch(tree_engine, 4).worked >= datetime.timedelta(hours=1)

    def test_unmeasured_running_turn_counts_nothing(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 4, DOING)
        core.start_turn(tree_engine, "s1")
        _backdate_spans(tree_engine, 5)

        _set_status(tree_engine, 4, DONE)

        assert core.get_branch(tree_engine, 4).worked == datetime.timedelta()

    def test_interrupted_turn_kept_at_last_progress(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 4, DOING)
        _turn_span(tree_engine, 4, 0, None, "s1", measured_until=5)

        core.start_turn(tree_engine, "s1")

        kept = _spans(tree_engine)[0]
        assert kept.confirmed
        assert kept.ended_at == _NOON + datetime.timedelta(minutes=5)
        assert core.get_branch(tree_engine, 4).worked == datetime.timedelta(minutes=5)

    def test_interrupted_unmeasured_turn_dropped(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 2, DOING, session_id="s1")
        _turn_span(tree_engine, 4, 0, 10, "s1")
        _turn_span(tree_engine, 2, 10, None, "s1")

        core.start_turn(tree_engine, "s1")

        [new] = _spans(tree_engine)
        assert (new.branch_id, new.confirmed, new.ended_at) == (2, False, None)

    def test_interrupted_split_turn_kept_up_to_last_measurement(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 2, DOING, session_id="s1")
        _turn_span(tree_engine, 4, 0, 10, "s1")
        _turn_span(tree_engine, 2, 10, None, "s1", measured_until=15)

        core.start_turn(tree_engine, "s1")

        kept_c, kept_a, _ = _spans(tree_engine)
        assert (kept_c.confirmed, kept_a.confirmed) == (True, True)
        assert core.get_branch(tree_engine, 4).worked == datetime.timedelta(minutes=10)
        assert core.get_branch(tree_engine, 2).worked == datetime.timedelta(minutes=15)

    def test_spans_not_in_undo_history(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING)
        before = _change_count(tree_engine)

        core.start_turn(tree_engine, "s1")
        core.end_turn(tree_engine, "s1")

        assert _change_count(tree_engine) == before


def _open_spans(engine: sqlalchemy.Engine) -> list[tuple[str, int]]:
    return sorted(
        (s.session_id, s.branch_id) for s in _spans(engine) if s.ended_at is None
    )


class TestSpanOnClaimedBranch:
    def test_start_opens_span_on_claimed_branch(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        _set_status(tree_engine, 3, DOING)

        core.start_turn(tree_engine, "s1")

        assert _open_spans(tree_engine) == [("s1", 4)]

    def test_claim_opens_span(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 3, DOING)
        core.start_turn(tree_engine, "s1")

        _set_status(tree_engine, 4, DOING, session_id="s1")

        assert _open_spans(tree_engine) == [("s1", 4)]
        assert [s.branch_id for s in _spans(tree_engine)] == [4]

    def test_other_doing_leaves_claimed_session(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        core.start_turn(tree_engine, "s1")
        core.start_turn(tree_engine, "s2")

        _set_status(tree_engine, 3, DOING)

        assert _open_spans(tree_engine) == [("s1", 4)]
        assert len(_spans(tree_engine)) == 1

    def test_claimed_branch_done_keeps_span(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        core.start_turn(tree_engine, "s1")

        _set_status(tree_engine, 4, DONE)

        assert _open_spans(tree_engine) == [("s1", 4)]

    def test_undo_claim_closes_span(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 3, DOING)
        _set_status(tree_engine, 4, DOING, session_id="s1")
        core.start_turn(tree_engine, "s1")

        core.undo(tree_engine)

        assert _open_spans(tree_engine) == []


class TestSpanFollowsClaim:
    """Each test starts with C (4, under A) doing, claimed by session s1, and a turn of s1
    running."""

    @pytest.fixture
    def engine(self, tree_engine: sqlalchemy.Engine) -> sqlalchemy.Engine:
        _set_status(tree_engine, 4, DOING, session_id="s1")
        core.start_turn(tree_engine, "s1")
        return tree_engine

    def test_claimed_todo_keeps_span(self, engine: sqlalchemy.Engine) -> None:
        _set_status(engine, 4, TODO)
        _set_status(engine, 2, TODO)

        assert _open_spans(engine) == [("s1", 4)]
        assert len(_spans(engine)) == 1

    def test_unchanged_claim_writes_nothing(self, engine: sqlalchemy.Engine) -> None:
        [before] = _spans(engine)

        core.edit_title(engine, 4, "x")

        [after] = _spans(engine)
        assert (after.id, after.ended_at) == (before.id, None)

    def test_two_sessions_keep_own_branch(self, engine: sqlalchemy.Engine) -> None:
        _set_status(engine, 3, DOING, session_id="s2")
        core.start_turn(engine, "s2")

        _set_status(engine, 4, TODO)

        assert _open_spans(engine) == [("s1", 4), ("s2", 3)]

    def test_prune_keeps_claimed_span(self, engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.PruneConfirmationNeededError) as error:
            core.prune_branch(engine, 4)
        core.prune_branch(engine, 4, confirmed=error.value.prune.token)

        assert _open_spans(engine) == [("s1", 4)]

    def test_claim_span_not_in_undo_history(self, engine: sqlalchemy.Engine) -> None:
        core.start_turn(engine, "s2")
        _set_status(engine, 3, DOING, session_id="s2")

        assert ("s2", 3) in _open_spans(engine)
        with sqlalchemy.orm.Session(engine) as session:
            change = session.scalars(
                sqlalchemy.select(models.Change).order_by(models.Change.id.desc())
            ).first()
            assert change is not None
            assert {row["table"] for row in change.rows} == {"branch"}


def _own(engine: sqlalchemy.Engine, branch_id: int, session_id: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id == branch_id)
            .values(owned=True, session_id=session_id, status=DOING)
        )


class TestSpanFollowsPath:
    def test_turn_splits_on_path_change(self, tree_engine: sqlalchemy.Engine) -> None:
        _own(tree_engine, 2, "s1")
        core.start_turn(tree_engine, "s1")

        _set_status(tree_engine, 4, DOING, session_id="s1")

        assert [(s.branch_id, s.ended_at is None) for s in _spans(tree_engine)] == [
            (2, False),
            (4, True),
        ]


def _add_span(
    engine: sqlalchemy.Engine,
    branch_id: int,
    minutes: float,
    *,
    ended: bool = True,
    output_tokens: int | None = None,
    cost: float | None = None,
) -> None:
    started = datetime.datetime(2026, 1, 1, 12, 0)
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.insert(models.WorkSpan).values(
                branch_id=branch_id,
                session_id="s",
                started_at=started,
                ended_at=started + datetime.timedelta(minutes=minutes)
                if ended
                else None,
                confirmed=ended,
                output_tokens=output_tokens,
                cost=cost,
            )
        )


class TestWorked:
    @pytest.mark.parametrize(
        ("worked", "tokens", "expected"),
        [
            pytest.param(datetime.timedelta(), 0, "-", id="zero"),
            pytest.param(datetime.timedelta(seconds=30), 0, "<1m", id="seconds"),
            pytest.param(datetime.timedelta(minutes=45), 0, "45m", id="minutes"),
            pytest.param(datetime.timedelta(minutes=65), 0, "1h 5m", id="hours"),
            pytest.param(datetime.timedelta(hours=26), 0, "26h 0m", id="over_a_day"),
            pytest.param(
                datetime.timedelta(minutes=65),
                1_400_000,
                "1h 5m · 1.4M tokens",
                id="time_and_tokens",
            ),
            pytest.param(datetime.timedelta(), 500, "<1k tokens", id="tokens_only"),
        ],
    )
    def test_format_work_without_cost(
        self, worked: datetime.timedelta, tokens: int, expected: str
    ) -> None:
        assert core.format_work(worked, tokens) == expected

    @pytest.mark.parametrize(
        ("worked", "tokens", "cost", "expected"),
        [
            pytest.param(
                datetime.timedelta(minutes=13),
                31_000,
                1.24,
                "13m · 31k tokens · $1.24",
                id="all",
            ),
            pytest.param(datetime.timedelta(), 0, 0.0, "-", id="zero"),
        ],
    )
    def test_format_work(
        self, worked: datetime.timedelta, tokens: int, cost: float, expected: str
    ) -> None:
        assert core.format_work(worked, tokens, cost) == expected

    @pytest.mark.parametrize(
        ("cost", "expected"),
        [
            pytest.param(0.004, "<$0.01", id="under_a_cent"),
            pytest.param(1.235, "$1.24", id="rounds_half_up"),
            pytest.param(12.0, "$12.00", id="dollars"),
        ],
    )
    def test_format_cost(self, cost: float, expected: str) -> None:
        assert core.format_cost(cost) == expected

    def test_branch_cost(self, tree_engine: sqlalchemy.Engine) -> None:
        _add_span(tree_engine, 4, 10, cost=0.5)

        assert core.get_branch(tree_engine, 2).cost == 0.5

    @pytest.mark.parametrize(
        ("tokens", "expected"),
        [
            pytest.param(500, "<1k", id="under_1k"),
            pytest.param(1_000, "1k", id="1k"),
            pytest.param(12_345, "12k", id="thousands"),
            pytest.param(999_499, "999k", id="just_under_1M"),
            pytest.param(999_500, "1.0M", id="rounds_to_1M"),
            pytest.param(1_400_000, "1.4M", id="millions"),
            pytest.param(12_340_000, "12.3M", id="tens_of_millions"),
        ],
    )
    def test_format_tokens(self, tokens: int, expected: str) -> None:
        assert core.format_tokens(tokens) == expected

    def test_tokens_sum_descendants(self, tree_engine: sqlalchemy.Engine) -> None:
        _add_span(tree_engine, 4, 10, output_tokens=100)
        _add_span(tree_engine, 2, 5, output_tokens=50)
        _add_span(tree_engine, 4, 5, ended=False, output_tokens=1000)
        _add_span(tree_engine, 3, 5)

        tokens = {i: core.get_branch(tree_engine, i).tokens for i in (1, 2, 3, 4)}

        assert tokens == {1: 1150, 2: 1150, 3: 0, 4: 1100}  # running turn included

    def test_cost_sums_descendants(self, tree_engine: sqlalchemy.Engine) -> None:
        _add_span(tree_engine, 4, 10, cost=1.5)
        _add_span(tree_engine, 2, 5, cost=0.25)
        _add_span(tree_engine, 2, 5)  # not measured
        _add_span(tree_engine, 4, 5, ended=False, cost=100.0)

        with sqlalchemy.orm.Session(tree_engine) as session:
            cost = {i: spans.cost(session, i) for i in (1, 2, 3, 4)}

        assert cost == {1: 101.75, 2: 101.75, 3: 0.0, 4: 101.5}  # running turn included

    def test_sums_descendants(self, tree_engine: sqlalchemy.Engine) -> None:
        _add_span(tree_engine, 4, 10)
        _add_span(tree_engine, 2, 5)

        worked = {i: core.get_branch(tree_engine, i).worked for i in (1, 2, 3, 4)}

        minutes = datetime.timedelta(minutes=1)
        assert worked == {
            1: 15 * minutes,
            2: 15 * minutes,
            3: 0 * minutes,
            4: 10 * minutes,
        }

    def test_counts_pruned_descendants(self, tree_engine: sqlalchemy.Engine) -> None:
        _add_span(tree_engine, 4, 10)
        with pytest.raises(core.PruneConfirmationNeededError) as error:
            core.prune_branch(tree_engine, 4)
        core.prune_branch(tree_engine, 4, confirmed=error.value.prune.token)

        assert core.get_branch(tree_engine, 2).worked == datetime.timedelta(minutes=10)

    def test_unmeasured_open_span_counts_nothing(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _add_span(tree_engine, 4, 10, ended=False)

        assert core.get_branch(tree_engine, 4).worked == datetime.timedelta()

    def test_unchanged_by_undo(self, tree_engine: sqlalchemy.Engine) -> None:
        _add_span(tree_engine, 4, 10)
        _set_status(tree_engine, 4, DOING)

        core.undo(tree_engine)

        assert core.get_branch(tree_engine, 4).worked == datetime.timedelta(minutes=10)


def _usage_line(
    message_id: str,
    at: datetime.datetime,
    model: str = "claude-opus-5-5",
    **usage: int,
) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "timestamp": f"{at.isoformat()}Z",
            "message": {"id": message_id, "model": model, "usage": usage},
        }
    )


def _transcript(tmp_path: pathlib.Path, *lines: str) -> pathlib.Path:
    path = tmp_path / "session.jsonl"
    path.write_text("".join(f"{line}\n" for line in lines))
    return path


_NOON = datetime.datetime(2026, 1, 1, 12, 0)


def _turn_span(
    engine: sqlalchemy.Engine,
    branch_id: int,
    start_minute: int,
    end_minute: int | None,
    session_id: str = "s",
    *,
    confirmed: bool = False,
    measured_until: int | None = None,
) -> None:
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.insert(models.WorkSpan).values(
                branch_id=branch_id,
                session_id=session_id,
                confirmed=confirmed,
                measured_until=None
                if measured_until is None
                else _NOON + datetime.timedelta(minutes=measured_until),
                started_at=_NOON + datetime.timedelta(minutes=start_minute),
                ended_at=None
                if end_minute is None
                else _NOON + datetime.timedelta(minutes=end_minute),
            )
        )


def _counts(engine: sqlalchemy.Engine) -> dict[int, tuple[int | None, ...]]:
    return {
        span.branch_id: (
            span.input_tokens,
            span.cache_creation_tokens,
            span.cache_read_tokens,
            span.output_tokens,
        )
        for span in _spans(engine)
    }


class TestEndTurnTokens:
    def test_records_counts_per_span(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, 10)
        _turn_span(tree_engine, 2, 10, None)
        path = _transcript(
            tmp_path,
            _usage_line(
                "m1",
                _NOON + datetime.timedelta(minutes=5),
                input_tokens=1,
                output_tokens=3,
            ),
            _usage_line("m2", _NOON + datetime.timedelta(minutes=15), output_tokens=5),
        )

        core.end_turn(tree_engine, "s", path)

        assert _counts(tree_engine) == {4: (1, 0, 0, 3), 2: (0, 0, 0, 5)}
        assert all(span.confirmed for span in _spans(tree_engine))

    def test_records_cost_per_span(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, 10)
        _turn_span(tree_engine, 2, 10, None)
        path = _transcript(
            tmp_path,
            _usage_line(
                "m1", _NOON + datetime.timedelta(minutes=5), output_tokens=1_000_000
            ),
            _usage_line(
                "m2", _NOON + datetime.timedelta(minutes=6), input_tokens=1_000_000
            ),
        )

        core.end_turn(tree_engine, "s", path)

        costs = {span.branch_id: span.cost for span in _spans(tree_engine)}
        assert costs == {4: pytest.approx(24), 2: 0.0}

    def test_unknown_model_leaves_cost_unknown(
        self,
        tree_engine: sqlalchemy.Engine,
        tmp_path: pathlib.Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _turn_span(tree_engine, 4, 0, 10)
        _turn_span(tree_engine, 2, 10, None)
        path = _transcript(
            tmp_path,
            _usage_line("m1", _NOON + datetime.timedelta(minutes=1), output_tokens=1),
            _usage_line(
                "m2", _NOON + datetime.timedelta(minutes=2), "gpt-9", output_tokens=1
            ),
            _usage_line(
                "m3", _NOON + datetime.timedelta(minutes=3), "gpt-9", output_tokens=1
            ),
            _usage_line("m4", _NOON + datetime.timedelta(minutes=15), output_tokens=1),
        )

        core.end_turn(tree_engine, "s", path)

        costs = {span.branch_id: span.cost for span in _spans(tree_engine)}
        assert costs == {4: None, 2: pytest.approx(20 / 1_000_000)}
        assert _counts(tree_engine)[4] == (0, 0, 0, 3)
        assert [r.getMessage() for r in caplog.records] == ["no price for model=gpt-9"]

    def test_span_without_messages_gets_zero(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, 10)
        _turn_span(tree_engine, 2, 10, None)
        path = _transcript(
            tmp_path,
            _usage_line("m1", _NOON + datetime.timedelta(minutes=5), output_tokens=3),
        )

        core.end_turn(tree_engine, "s", path)

        assert _counts(tree_engine)[2] == (0, 0, 0, 0)

    def test_boundary_message_counted_once(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, 10)
        _turn_span(tree_engine, 2, 10, None)
        path = _transcript(
            tmp_path,
            _usage_line("m1", _NOON + datetime.timedelta(minutes=10), output_tokens=3),
        )

        core.end_turn(tree_engine, "s", path)

        assert _counts(tree_engine) == {4: (0, 0, 0, 3), 2: (0, 0, 0, 0)}

    def test_ignores_messages_before_turn(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, None)
        path = _transcript(
            tmp_path,
            _usage_line("m1", _NOON - datetime.timedelta(hours=1), output_tokens=3),
        )

        core.end_turn(tree_engine, "s", path)

        assert _counts(tree_engine) == {4: (0, 0, 0, 0)}

    def test_missing_transcript_still_confirms(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, None)

        core.end_turn(tree_engine, "s", tmp_path / "missing.jsonl")

        [span] = _spans(tree_engine)
        assert span.confirmed
        assert span.cost is None
        assert _counts(tree_engine) == {4: (None, None, None, None)}

    def test_no_transcript_path(self, tree_engine: sqlalchemy.Engine) -> None:
        _turn_span(tree_engine, 4, 0, None)

        core.end_turn(tree_engine, "s")

        [span] = _spans(tree_engine)
        assert span.confirmed
        assert _counts(tree_engine) == {4: (None, None, None, None)}

    def test_other_session_untouched(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, None, session_id="t")
        path = _transcript(
            tmp_path,
            _usage_line("m1", _NOON + datetime.timedelta(minutes=5), output_tokens=3),
        )

        core.end_turn(tree_engine, "s", path)

        [span] = _spans(tree_engine)
        assert not span.confirmed
        assert _counts(tree_engine) == {4: (None, None, None, None)}

    def test_unexpected_read_error_still_confirms(
        self,
        tree_engine: sqlalchemy.Engine,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _turn_span(tree_engine, 4, 0, None)

        def fail(
            path: pathlib.Path, since: datetime.datetime
        ) -> list[transcript.Message]:
            raise RuntimeError("boom")

        monkeypatch.setattr(transcript, "read_messages", fail)

        core.end_turn(tree_engine, "s", tmp_path / "session.jsonl")

        [span] = _spans(tree_engine)
        assert span.confirmed
        assert _counts(tree_engine) == {4: (None, None, None, None)}

    def test_failed_write_still_confirms(
        self,
        tree_engine: sqlalchemy.Engine,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _turn_span(tree_engine, 4, 0, None)
        too_big = transcript.Message(
            "m1",
            _NOON + datetime.timedelta(minutes=5),
            transcript.Usage(output=2**70),
            "claude-opus-5-5",
        )

        def read(
            path: pathlib.Path, since: datetime.datetime
        ) -> list[transcript.Message]:
            return [too_big]

        monkeypatch.setattr(transcript, "read_messages", read)

        core.end_turn(tree_engine, "s", tmp_path / "session.jsonl")

        [span] = _spans(tree_engine)
        assert span.confirmed
        assert _counts(tree_engine) == {4: (None, None, None, None)}


def _minute(minute: int) -> datetime.datetime:
    return _NOON + datetime.timedelta(minutes=minute)


def _agent_spans(engine: sqlalchemy.Engine) -> list[models.WorkSpan]:
    return [span for span in _spans(engine) if span.agent_id is not None]


def _agent_transcript(tmp_path: pathlib.Path, name: str, *lines: str) -> pathlib.Path:
    path = tmp_path / f"agent-{name}.jsonl"
    path.write_text("".join(f"{line}\n" for line in lines))
    return path


class TestRecordAgent:
    def test_counts_on_branch_of_span_at_first_message(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, 10)
        _turn_span(tree_engine, 2, 10, None)
        path = _agent_transcript(
            tmp_path,
            "a1",
            _usage_line("m1", _minute(5), input_tokens=1, output_tokens=3),
            _usage_line("m2", _minute(15), output_tokens=5),
        )

        core.record_agent(tree_engine, "s", "a1", path)

        [span] = _agent_spans(tree_engine)
        assert (span.branch_id, span.session_id, span.agent_id) == (4, "s", "a1")
        assert (
            span.input_tokens,
            span.cache_creation_tokens,
            span.cache_read_tokens,
            span.output_tokens,
        ) == (1, 0, 0, 8)
        assert span.confirmed
        assert span.started_at == span.ended_at == _minute(5)
        assert span.cost == pytest.approx((1 * 4 + 8 * 20) / 1_000_000)

    def test_open_turn_span_counts(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        core.link_session(tree_engine, 4, "s")  # else committing closes the open span
        _set_status(tree_engine, 4, DOING)
        _turn_span(tree_engine, 4, 0, None)
        path = _agent_transcript(
            tmp_path, "a1", _usage_line("m1", _minute(5), output_tokens=3)
        )

        core.record_agent(tree_engine, "s", "a1", path)

        [agent] = _agent_spans(tree_engine)
        assert agent.branch_id == 4
        [turn] = [span for span in _spans(tree_engine) if span.agent_id is None]
        assert (turn.ended_at, turn.confirmed) == (None, False)

    def test_after_turn_ended_counts_on_spawn_branch(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, 10, confirmed=True)
        _turn_span(tree_engine, 2, 20, 30, confirmed=True)
        path = _agent_transcript(
            tmp_path,
            "a1",
            _usage_line("m1", _minute(5), output_tokens=3),
            _usage_line("m2", _minute(25), output_tokens=5),
        )

        core.record_agent(tree_engine, "s", "a1", path)

        [span] = _agent_spans(tree_engine)
        assert (span.branch_id, span.output_tokens) == (4, 8)

    def test_reply_after_turn_ended_counts_on_spawn_branch(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        # A background agent spawned at the end of a turn answers after its Stop.
        _turn_span(tree_engine, 4, 0, 10, confirmed=True)
        _turn_span(tree_engine, 2, 15, None)
        path = _agent_transcript(
            tmp_path,
            "a1",
            json.dumps({"type": "user", "timestamp": f"{_minute(9).isoformat()}Z"}),
            _usage_line("m1", _minute(12), output_tokens=3),
        )

        core.record_agent(tree_engine, "s", "a1", path)

        [span] = _agent_spans(tree_engine)
        assert (span.branch_id, span.output_tokens) == (4, 3)
        assert span.started_at == span.ended_at == _minute(9)

    def test_refire_replaces_row(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, None)
        first = _usage_line("m1", _minute(5), output_tokens=3)
        path = _agent_transcript(tmp_path, "a1", first)
        core.record_agent(tree_engine, "s", "a1", path)
        _agent_transcript(
            tmp_path, "a1", first, _usage_line("m2", _minute(6), output_tokens=5)
        )

        core.record_agent(tree_engine, "s", "a1", path)

        [span] = _agent_spans(tree_engine)
        assert span.output_tokens == 8

    def test_separate_agents_get_separate_rows(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, None)
        line = _usage_line("m1", _minute(5), output_tokens=3)

        core.record_agent(
            tree_engine, "s", "a1", _agent_transcript(tmp_path, "a1", line)
        )
        core.record_agent(
            tree_engine, "s", "a2", _agent_transcript(tmp_path, "a2", line)
        )

        assert sorted(span.agent_id or "" for span in _agent_spans(tree_engine)) == [
            "a1",
            "a2",
        ]

    def test_no_span_at_first_message_records_nothing(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 10, 20)
        path = _agent_transcript(
            tmp_path, "a1", _usage_line("m1", _minute(5), output_tokens=3)
        )

        core.record_agent(tree_engine, "s", "a1", path)

        assert _agent_spans(tree_engine) == []

    def test_spawned_without_focus_records_nothing(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, 10, confirmed=True)
        path = _agent_transcript(
            tmp_path, "a1", _usage_line("m1", _minute(15), output_tokens=3)
        )

        core.record_agent(tree_engine, "s", "a1", path)

        assert _agent_spans(tree_engine) == []

    def test_other_session_span_ignored(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, 10, session_id="other")
        path = _agent_transcript(
            tmp_path, "a1", _usage_line("m1", _minute(5), output_tokens=3)
        )

        core.record_agent(tree_engine, "s", "a1", path)

        assert _agent_spans(tree_engine) == []

    def test_empty_transcript_records_nothing(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, None)
        path = _agent_transcript(tmp_path, "a1", json.dumps({"type": "user"}))

        core.record_agent(tree_engine, "s", "a1", path)

        assert _agent_spans(tree_engine) == []

    def test_unreadable_transcript_logs_warning(
        self,
        tree_engine: sqlalchemy.Engine,
        tmp_path: pathlib.Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _turn_span(tree_engine, 4, 0, None)

        core.record_agent(tree_engine, "s", "a1", tmp_path / "missing.jsonl")

        assert _agent_spans(tree_engine) == []
        [record] = caplog.records
        assert "could not read transcript" in record.getMessage()

    def test_unknown_model_leaves_cost_unknown(
        self,
        tree_engine: sqlalchemy.Engine,
        tmp_path: pathlib.Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _turn_span(tree_engine, 4, 0, None)
        path = _agent_transcript(
            tmp_path,
            "a1",
            _usage_line("m1", _minute(5), output_tokens=3),
            _usage_line("m2", _minute(6), "gpt-9", output_tokens=2),
        )

        core.record_agent(tree_engine, "s", "a1", path)

        [span] = _agent_spans(tree_engine)
        assert (span.output_tokens, span.cost) == (5, None)
        assert [r.getMessage() for r in caplog.records] == ["no price for model=gpt-9"]

    def test_agent_span_survives_turn_hooks(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, None)
        agent_path = _agent_transcript(
            tmp_path, "a1", _usage_line("m1", _minute(5), output_tokens=3)
        )
        core.record_agent(tree_engine, "s", "a1", agent_path)
        main_path = _transcript(
            tmp_path, _usage_line("m9", _minute(5), output_tokens=100)
        )

        core.end_turn(tree_engine, "s", main_path)
        core.start_turn(tree_engine, "s")

        [span] = _agent_spans(tree_engine)
        assert (span.branch_id, span.output_tokens) == (4, 3)
        assert span.started_at == span.ended_at == _minute(5)

    def test_counts_in_branch_sums(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _turn_span(tree_engine, 4, 0, 10, confirmed=True)
        path = _agent_transcript(
            tmp_path, "a1", _usage_line("m1", _minute(5), output_tokens=8)
        )
        with sqlalchemy.orm.Session(tree_engine) as session:
            worked_before = spans.worked(session, 2)

        core.record_agent(tree_engine, "s", "a1", path)

        with sqlalchemy.orm.Session(tree_engine) as session:
            assert spans.output_tokens(session, 2) == 8
            assert spans.worked(session, 2) == worked_before


def _agent_status(
    engine: sqlalchemy.Engine, branch_id: int, status: models.Status, agent_id: str
) -> None:
    try:
        core.set_status(engine, branch_id, status, session_id="s", agent_id=agent_id)
    except core.ConfirmationNeededError as error:
        core.set_status(
            engine,
            branch_id,
            status,
            session_id="s",
            agent_id=agent_id,
            confirmed=error.change.token,
        )


def _path_times(engine: sqlalchemy.Engine, agent_id: str) -> list[datetime.datetime]:
    with sqlalchemy.orm.Session(engine) as session:
        return list(
            session.scalars(
                sqlalchemy.select(models.PathChange.at)
                .where(models.PathChange.agent_id == agent_id)
                .order_by(models.PathChange.id)
            )
        )


def _agent_tokens(engine: sqlalchemy.Engine) -> dict[int, int | None]:
    return {span.branch_id: span.output_tokens for span in _agent_spans(engine)}


class TestRecordAgentPath:
    """Session s owns A (2), doing; C (4, under A) gets D (5) under it. A turn of s runs
    on A."""

    @pytest.fixture
    def engine(self, tree_engine: sqlalchemy.Engine) -> sqlalchemy.Engine:
        core.create_branch(tree_engine, 4, "D")
        _own(tree_engine, 2, "s")
        core.start_turn(tree_engine, "s")
        return tree_engine

    def _transcript(
        self, engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> pathlib.Path:
        [turn] = _spans(engine)
        _agent_status(engine, 4, DOING, "a")
        _agent_status(engine, 5, DOING, "a")
        _agent_status(engine, 5, DONE, "a")
        claimed, deeper, done = _path_times(engine, "a")
        before = turn.started_at + (claimed - turn.started_at) / 2
        return _agent_transcript(
            tmp_path,
            "a",
            _usage_line("m1", before, output_tokens=1),
            _usage_line("m2", claimed, output_tokens=2),
            _usage_line("m3", deeper, output_tokens=4),
            _usage_line("m4", done, output_tokens=8),
        )

    def test_agent_tokens_split_by_path(
        self, engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        path = self._transcript(engine, tmp_path)
        core.end_agent(engine, "s", "a")

        core.record_agent(engine, "s", "a", path)

        assert _agent_tokens(engine) == {2: 1, 4: 10, 5: 4}

    def test_rerecord_replaces_agent_spans(
        self, engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        path = self._transcript(engine, tmp_path)
        core.record_agent(engine, "s", "a", path)

        core.record_agent(engine, "s", "a", path)

        assert sorted(
            (span.branch_id, span.output_tokens) for span in _agent_spans(engine)
        ) == [(2, 1), (4, 10), (5, 4)]
        with sqlalchemy.orm.Session(engine) as session:
            assert spans.output_tokens(session, 2) == 15

    def test_agent_without_claim_unchanged(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s")
        core.start_turn(tree_engine, "s")
        [turn] = _spans(tree_engine)
        later = turn.started_at + datetime.timedelta(seconds=1)
        path = _agent_transcript(
            tmp_path,
            "a",
            _usage_line("m1", turn.started_at, output_tokens=1),
            _usage_line("m2", later, output_tokens=2),
        )

        core.record_agent(tree_engine, "s", "a", path)

        assert _agent_tokens(tree_engine) == {4: 3}

    def test_path_on_removed_branch_falls_back(
        self, engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        [turn] = _spans(engine)
        new = core.create_branch(engine, 4, "E")
        _agent_status(engine, new, DOING, "a")
        [claimed] = _path_times(engine, "a")
        core.end_agent(engine, "s", "a")
        core.undo(engine)
        core.undo(engine)
        path = _agent_transcript(
            tmp_path,
            "a",
            _usage_line("m1", turn.started_at, output_tokens=1),
            _usage_line("m2", claimed, output_tokens=2),
        )

        core.record_agent(engine, "s", "a", path)

        assert _agent_tokens(engine) == {2: 3}


def _open_span(engine: sqlalchemy.Engine) -> models.WorkSpan:
    [span] = [span for span in _spans(engine) if span.ended_at is None]
    return span


class TestProgress:
    def _running_turn(
        self, engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> pathlib.Path:
        core.link_session(engine, 2, "s")
        _set_status(engine, 2, DOING)
        _turn_span(engine, 4, 0, 10)
        _turn_span(engine, 2, 10, None)
        return _transcript(
            tmp_path,
            _usage_line("m1", _NOON + datetime.timedelta(minutes=5), output_tokens=3),
            _usage_line("m2", _NOON + datetime.timedelta(minutes=15), output_tokens=5),
        )

    def test_records_running_turn(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        path = self._running_turn(tree_engine, tmp_path)

        core.progress(tree_engine, "s", path)

        assert _counts(tree_engine) == {4: (0, 0, 0, 3), 2: (0, 0, 0, 5)}
        assert not any(span.confirmed for span in _spans(tree_engine))
        assert _open_span(tree_engine).measured_until is not None

    def test_totals_include_running_turn(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        path = self._running_turn(tree_engine, tmp_path)

        core.progress(tree_engine, "s", path)

        span = _open_span(tree_engine)
        assert span.measured_until is not None
        running = span.measured_until - span.started_at
        assert core.get_branch(tree_engine, 4).tokens == 3
        assert core.get_branch(tree_engine, 1).tokens == 8
        assert core.get_branch(tree_engine, 4).worked == datetime.timedelta(minutes=10)
        assert core.get_branch(tree_engine, 2).worked == (
            datetime.timedelta(minutes=10) + running
        )

    def test_after_stop_changes_nothing(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        path = self._running_turn(tree_engine, tmp_path)
        core.end_turn(tree_engine, "s", path)
        stopped = _counts(tree_engine)
        later = _usage_line("m3", models.utc_now(), output_tokens=100)
        path.write_text(path.read_text() + later + "\n")

        core.progress(tree_engine, "s", path)

        assert _counts(tree_engine) == stopped
        assert all(span.measured_until is None for span in _spans(tree_engine))

    def test_unreadable_transcript_keeps_counts(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _set_status(tree_engine, 2, DOING, session_id="s1")
        _turn_span(tree_engine, 2, 0, None)

        core.progress(tree_engine, "s", tmp_path / "missing.jsonl")

        assert _counts(tree_engine) == {2: (None, None, None, None)}
        assert _open_span(tree_engine).measured_until is None

    def test_time_stops_at_last_progress(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        path = self._running_turn(tree_engine, tmp_path)
        core.progress(tree_engine, "s", path)

        first = core.get_branch(tree_engine, 2).worked
        measured_until = _open_span(tree_engine).measured_until
        assert measured_until is not None
        assert wait_for(lambda: models.utc_now() > measured_until)

        assert core.get_branch(tree_engine, 2).worked == first


class TestInterruptedThenFocusChange:
    """After Esc (no Stop), focus changes must not make the dead turn's idle time count."""

    def _interrupted(self, engine: sqlalchemy.Engine) -> None:
        _set_status(engine, 4, DOING)
        _turn_span(engine, 4, 0, None, "s1", measured_until=10)
        _set_status(
            engine, 4, DONE
        )  # focus to A: the span on C closes now, one on A opens
        _set_status(engine, 2, DONE)  # no focus: the dead turn's span on A closes too

    def test_totals_stop_at_last_measurement(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        self._interrupted(tree_engine)

        assert core.get_branch(tree_engine, 4).worked == datetime.timedelta(minutes=10)
        assert core.get_branch(tree_engine, 2).worked == datetime.timedelta(minutes=10)

    def test_next_prompt_keeps_only_measured_time(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        self._interrupted(tree_engine)

        core.start_turn(tree_engine, "s1")

        [kept] = _spans(tree_engine)
        assert (kept.branch_id, kept.confirmed) == (4, True)
        assert kept.ended_at == _NOON + datetime.timedelta(minutes=10)

    def test_legacy_unmeasured_closed_span_counts_nothing(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        _turn_span(tree_engine, 4, 0, 60, "old")

        assert core.get_branch(tree_engine, 4).worked == datetime.timedelta()


class TestProgressAcrossClaimSwitch:
    def test_split_turn_measured_on_both_spans(
        self, tree_engine: sqlalchemy.Engine, tmp_path: pathlib.Path
    ) -> None:
        _set_status(tree_engine, 4, DOING, session_id="s")
        core.start_turn(tree_engine, "s")
        core.undo(tree_engine)
        _set_status(tree_engine, 2, DOING, session_id="s")
        first, second = _spans(tree_engine)
        assert first.ended_at is not None
        later = second.started_at + datetime.timedelta(microseconds=1)  # past the split
        path = _transcript(
            tmp_path,
            _usage_line("m1", first.started_at, output_tokens=3),
            _usage_line("m2", later, output_tokens=5),
        )
        assert wait_for(lambda: models.utc_now() > later)

        core.progress(tree_engine, "s", path)

        first, second = _spans(tree_engine)
        assert (first.output_tokens, second.output_tokens) == (3, 5)
        assert second.measured_until is not None
        assert first.ended_at is not None
        assert (
            core.get_branch(tree_engine, 4).worked == first.ended_at - first.started_at
        )
        assert core.get_branch(tree_engine, 2).worked == (
            first.ended_at - first.started_at
        ) + (second.measured_until - second.started_at)


class TestSessionBranch:
    def test_none(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 4, DOING)

        assert core.session_branch(tree_engine, "s1") is None

    def test_claimed(self, tree_engine: sqlalchemy.Engine) -> None:
        _set_status(tree_engine, 3, DOING)
        _set_status(tree_engine, 4, DOING, session_id="s1")

        assert core.session_branch(tree_engine, "s1") == (4, "C")


class TestLinkSession:
    def test_happy_path(self, tree_engine: sqlalchemy.Engine) -> None:
        linked = core.link_session(tree_engine, 2, "s1")

        branch = core.get_branch(tree_engine, 2)
        assert linked == "s1"
        assert branch.session_id == "s1"
        assert branch.status is TODO

    def test_keeps_existing_session(self, tree_engine: sqlalchemy.Engine) -> None:
        core.link_session(tree_engine, 2, "s1")

        linked = core.link_session(tree_engine, 2, "s2")

        assert linked == "s1"
        assert core.get_branch(tree_engine, 2).session_id == "s1"

    def test_undo_unlinks(self, tree_engine: sqlalchemy.Engine) -> None:
        core.link_session(tree_engine, 2, "s1")

        step = core.undo(tree_engine)

        assert step.label == "start session for #2"
        assert core.get_branch(tree_engine, 2).session_id is None

    def test_pruned_refused(self, tree_engine: sqlalchemy.Engine) -> None:
        with pytest.raises(core.PruneConfirmationNeededError) as error:
            core.prune_branch(tree_engine, 4)
        core.prune_branch(tree_engine, 4, confirmed=error.value.prune.token)

        with pytest.raises(core.BranchPrunedError):
            core.link_session(tree_engine, 4, "s1")

    def test_doing_by_linked_session_keeps_link(
        self, tree_engine: sqlalchemy.Engine
    ) -> None:
        core.link_session(tree_engine, 2, "s1")

        _set_status(tree_engine, 2, DOING, session_id="s1")

        assert core.get_branch(tree_engine, 2).session_id == "s1"
