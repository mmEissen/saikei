import concurrent.futures
import datetime
import multiprocessing
import pathlib
import threading

import alembic.command
import pytest
import sqlalchemy
import sqlalchemy.event
import sqlalchemy.orm

import saikei
from saikei import core, db, models


class TestVersion:
    def test_happy_path(self) -> None:
        # Arrange
        expected = saikei.__version__

        # Act
        actual = core.version()

        # Assert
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
        # Arrange / Act
        actual = core.is_local_host(host)

        # Assert
        assert actual is True

    @pytest.mark.parametrize(
        "host",
        [
            pytest.param("0.0.0.0", id="all_interfaces"),
            pytest.param("192.168.1.10", id="lan_address"),
        ],
    )
    def test_false_for_network_hosts(self, host: str) -> None:
        # Arrange / Act
        actual = core.is_local_host(host)

        # Assert
        assert actual is False


def _goals(engine: sqlalchemy.Engine) -> list[models.Branch]:
    with sqlalchemy.orm.Session(engine, expire_on_commit=False) as session:
        return list(session.scalars(sqlalchemy.select(models.Branch)))


class TestInitProject:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        expected = tmp_path / ".bonsai" / "bonsai.db"

        # Act
        actual = core.init_project(tmp_path, "AiProjMan", "Build a tool")

        # Assert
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
        # Arrange
        database = core.init_project(tmp_path, "First")
        before = database.read_bytes()

        # Act / Assert
        with pytest.raises(core.ProjectExistsError):
            core.init_project(tmp_path, "Second")
        assert database.read_bytes() == before

    def test_allows_project_inside_another(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        inner = tmp_path / "sub"
        inner.mkdir()
        outer_database = core.init_project(tmp_path, "Outer")

        # Act
        inner_database = core.init_project(inner, "Inner")

        # Assert
        assert outer_database.is_file()
        assert inner_database.is_file()

    def test_completes_leftover_folder(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        (tmp_path / ".bonsai").mkdir()

        # Act
        database = core.init_project(tmp_path, "Project")

        # Assert
        assert database.is_file()
        assert (tmp_path / ".bonsai" / ".gitignore").is_file()

    def test_failed_init_leaves_no_project(
        self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Arrange
        def fail(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("migration failed")

        with monkeypatch.context() as patch:
            patch.setattr(alembic.command, "upgrade", fail)
            with pytest.raises(RuntimeError):
                core.init_project(tmp_path, "First")

        # Act
        database = core.init_project(tmp_path, "Second")

        # Assert
        assert [goal.title for goal in _goals(db.open_database(database))] == ["Second"]
        assert not [p for p in database.parent.iterdir() if ".init-" in p.name]

    def test_parallel_inits_create_one_root_goal(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        context = multiprocessing.get_context("spawn")

        # Act
        with concurrent.futures.ProcessPoolExecutor(4, mp_context=context) as pool:
            results = list(pool.map(_init_and_report, [tmp_path] * 4))

        # Assert
        assert sorted(results) == ["exists", "exists", "exists", "ok"]
        assert len(_goals(core.open_project(tmp_path))) == 1

    @pytest.mark.parametrize(
        "title", [pytest.param("", id="empty"), pytest.param("   ", id="blank")]
    )
    def test_refuses_empty_title(self, tmp_path: pathlib.Path, title: str) -> None:
        # Arrange / Act / Assert
        with pytest.raises(core.EmptyTitleError):
            core.init_project(tmp_path, title)
        assert not (tmp_path / ".bonsai").exists()


class TestOpenProject:
    def test_happy_path(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        core.init_project(tmp_path, "Project")
        nested = tmp_path / "a" / "b"
        nested.mkdir(parents=True)

        # Act
        engine = core.open_project(nested)

        # Assert
        assert [goal.title for goal in _goals(engine)] == ["Project"]

    def test_raises_outside_project(self, tmp_path: pathlib.Path) -> None:
        # Arrange / Act / Assert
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
    core.init_project(tmp_path, "Root")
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
        # Arrange
        root_id = _root_id(project_engine)

        # Act
        branch_id = core.create_branch(project_engine, root_id, "Child", "Do it")

        # Assert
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
        # Arrange
        root_id = _root_id(project_engine)
        a_id = core.create_branch(project_engine, root_id, "A")
        core.create_branch(project_engine, root_id, "B")

        # Act
        core.create_branch(project_engine, a_id, "C")

        # Assert
        ranks = _ranks(project_engine)
        assert ranks == {"Root": 0, "B": -1, "A": -2, "C": -3}
        assert sorted(ranks, key=ranks.__getitem__) == ["C", "A", "B", "Root"]

    def test_keeps_ties(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        root_id = _root_id(project_engine)
        core.create_branch(project_engine, root_id, "A")
        core.create_branch(project_engine, root_id, "B")
        _update(project_engine, "A", rank=-5)
        _update(project_engine, "B", rank=-5)

        # Act
        core.create_branch(project_engine, root_id, "C")

        # Assert
        ranks = _ranks(project_engine)
        assert ranks["A"] == ranks["B"]
        assert ranks["A"] < ranks["C"] == -1

    def test_refuses_missing_parent(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        before = _ranks(project_engine)

        # Act / Assert
        with pytest.raises(core.BranchNotFoundError):
            core.create_branch(project_engine, 999, "Orphan")
        assert _ranks(project_engine) == before

    def test_refuses_pruned_parent(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        child_id = core.create_branch(project_engine, _root_id(project_engine), "Old")
        _update(project_engine, "Old", pruned_at=datetime.datetime(2026, 11, 22))
        before = _ranks(project_engine)

        # Act / Assert
        with pytest.raises(core.BranchPrunedError, match=r"^branch \d+ is pruned$"):
            core.create_branch(project_engine, child_id, "New")
        assert _ranks(project_engine) == before

    def test_refuses_done_parent(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        child_id = core.create_branch(
            project_engine, _root_id(project_engine), "Finished"
        )
        _update(project_engine, "Finished", status=models.Status.DONE)
        before = _ranks(project_engine)

        # Act / Assert
        with pytest.raises(
            core.BranchDoneError,
            match="a done branch cannot get new sub-branches",
        ):
            core.create_branch(project_engine, child_id, "New")
        assert _ranks(project_engine) == before

    def test_concurrent_branch_keeps_child_above_parent(
        self, tmp_path: pathlib.Path, project_engine: sqlalchemy.Engine
    ) -> None:
        # Arrange: right before this connection shifts ranks, another connection branches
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
                and statement.startswith("UPDATE")
                and not other.is_alive()
            ):
                other.start()
                # Without a lock held, the other branch completes within this wait.
                other.join(timeout=0.3)

        sqlalchemy.event.listen(project_engine, "before_cursor_execute", interleave)

        # Act
        child_id = core.create_branch(project_engine, parent_id, "Child")
        other.join()

        # Assert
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
        # Arrange
        before = _ranks(project_engine)

        # Act / Assert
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
        # Arrange
        expected = [
            (0, tree["A"], "A", tree["Root"]),
            (1, tree["B"], "B", tree["Root"]),
            (2, tree["Root"], "Root", None),
        ]

        # Act
        views = core.list_branches(project_engine)

        # Assert
        assert [(v.rank, v.id, v.title, v.parent_id) for v in views] == expected

    def test_hides_done_by_default(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        _update(project_engine, "A", status=models.Status.DONE)

        # Act
        default = core.list_branches(project_engine)
        everything = core.list_branches(project_engine, include_done=True)

        # Assert
        assert [(v.rank, v.title) for v in default] == [(0, "B"), (1, "Root")]
        assert [v.title for v in everything] == ["A", "B", "Root"]

    def test_hides_pruned(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 23))

        # Act
        views = core.list_branches(project_engine, include_done=True)

        # Assert
        assert [v.title for v in views] == ["B", "Root"]

    def test_dense_rank_for_ties(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        _update(project_engine, "A", rank=-5)
        _update(project_engine, "B", rank=-5)

        # Act
        views = core.list_branches(project_engine)

        # Assert
        assert [v.rank for v in views] == [0, 0, 1]
        assert [v.id for v in views] == [tree["A"], tree["B"], tree["Root"]]


class TestGetGoal:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        c_id = core.create_branch(project_engine, tree["A"], "C", "Do C")

        # Act
        details = core.get_branch(project_engine, c_id)

        # Assert
        assert details == core.BranchDetails(
            id=c_id,
            title="C",
            goal="Do C",
            status=models.Status.TODO,
            parent_id=tree["A"],
            parent_title="A",
            children=(),
            pruned=False,
        )

    def test_root_with_children(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange / Act
        details = core.get_branch(project_engine, tree["Root"])

        # Assert
        assert details.parent_id is None
        assert details.parent_title is None
        assert details.children == (
            core.BranchRef(tree["A"], "A"),
            core.BranchRef(tree["B"], "B"),
        )

    def test_leaves_out_pruned_children(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 23))

        # Act
        details = core.get_branch(project_engine, tree["Root"])

        # Assert
        assert details.children == (core.BranchRef(tree["B"], "B"),)

    def test_shows_done_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        _update(project_engine, "A", status=models.Status.DONE)

        # Act
        details = core.get_branch(project_engine, tree["A"])

        # Assert
        assert details.status is models.Status.DONE

    def test_raises_for_missing_goal(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange / Act / Assert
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
        # Arrange / Act / Assert
        with pytest.raises(core.InvalidTitleError, match="single line"):
            core.create_branch(project_engine, _root_id(project_engine), title)

    def test_init_project_refuses(self, tmp_path: pathlib.Path) -> None:
        # Arrange / Act / Assert
        with pytest.raises(core.InvalidTitleError):
            core.init_project(tmp_path, "Two\nlines")
        assert not (tmp_path / ".bonsai").exists()

    def test_empty_title_is_an_invalid_title(self) -> None:
        # Arrange / Act / Assert
        assert issubclass(core.EmptyTitleError, core.InvalidTitleError)


class TestGetGoalPruned:
    def test_marks_pruned_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 23))

        # Act
        pruned = core.get_branch(project_engine, tree["A"])
        live = core.get_branch(project_engine, tree["B"])

        # Assert
        assert pruned.pruned is True
        assert live.pruned is False


class TestTreeNodes:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        core.create_branch(project_engine, tree["A"], "C")
        _update(project_engine, "B", status=models.Status.DONE)

        # Act
        nodes = core.tree_nodes(project_engine)

        # Assert
        assert sorted(n.title for n in nodes) == ["A", "B", "C", "Root"]
        assert {n.title: n.status for n in nodes}["B"] is models.Status.DONE

    def test_hides_pruned_subtree(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        core.create_branch(project_engine, tree["A"], "C")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 23))

        # Act
        nodes = core.tree_nodes(project_engine)

        # Assert
        assert sorted(n.title for n in nodes) == ["B", "Root"]


class TestEditTitle:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange / Act
        core.edit_title(project_engine, tree["A"], "A2")

        # Assert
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
        # Arrange / Act / Assert
        with pytest.raises(core.InvalidTitleError):
            core.edit_title(project_engine, tree["A"], title)
        assert core.get_branch(project_engine, tree["A"]).title == "A"

    def test_refuses_missing_goal(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange / Act / Assert
        with pytest.raises(core.BranchNotFoundError):
            core.edit_title(project_engine, 999, "X")

    def test_refuses_pruned_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        # Act / Assert
        with pytest.raises(core.BranchPrunedError):
            core.edit_title(project_engine, tree["A"], "X")
        assert core.get_branch(project_engine, tree["A"]).title == "A"

    def test_edits_done_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        _update(project_engine, "A", status=models.Status.DONE)

        # Act
        core.edit_title(project_engine, tree["A"], "Finished A")

        # Assert
        assert core.get_branch(project_engine, tree["A"]).title == "Finished A"


class TestEditGoal:
    def test_happy_path(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange / Act
        core.edit_goal(project_engine, tree["A"], "line 1\nline 2")

        # Assert
        assert core.get_branch(project_engine, tree["A"]).goal == "line 1\nline 2"

    def test_allows_empty(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        core.edit_goal(project_engine, tree["A"], "something")

        # Act
        core.edit_goal(project_engine, tree["A"], "")

        # Assert
        assert core.get_branch(project_engine, tree["A"]).goal == ""

    def test_refuses_missing_goal(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange / Act / Assert
        with pytest.raises(core.BranchNotFoundError):
            core.edit_goal(project_engine, 999, "X")

    def test_refuses_pruned_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        # Act / Assert
        with pytest.raises(core.BranchPrunedError):
            core.edit_goal(project_engine, tree["A"], "X")
        assert core.get_branch(project_engine, tree["A"]).goal == ""
