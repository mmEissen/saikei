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

    def test_refuses_hidden_parent(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        old_id = core.create_branch(project_engine, _root_id(project_engine), "Old")
        child_id = core.create_branch(project_engine, old_id, "Child")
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

    def test_hides_pruned_subtree(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        core.create_branch(project_engine, tree["A"], "A1")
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

    def test_refuses_hidden_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        child_id = core.create_branch(project_engine, tree["A"], "A1")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        # Act / Assert
        with pytest.raises(core.BranchPrunedError):
            core.edit_title(project_engine, child_id, "X")
        assert core.get_branch(project_engine, child_id).title == "A1"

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

    def test_refuses_hidden_goal(
        self, project_engine: sqlalchemy.Engine, tree: dict[str, int]
    ) -> None:
        # Arrange
        child_id = core.create_branch(project_engine, tree["A"], "A1")
        _update(project_engine, "A", pruned_at=datetime.datetime(2026, 11, 24))

        # Act / Assert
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
                "x1",
                "tie",
                "c2",
                [["c2", "x1"], ["c1"], ["B"], ["X"], ["Root"]],
                id="tie",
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
                "B",
                "tie",
                "c1",
                [["c2"], ["x1"], ["c1"], ["B"], ["X"], ["Root"]],
                id="tie_with_own_child_lifts_it",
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
        # Arrange
        ids = _plant(project_engine, _ROWS)

        # Act
        result = core.move_branch(
            project_engine, ids[branch], core.Placement(placement), ids[target]
        )

        # Assert
        assert _rows(project_engine) == expected
        assert result.message is None

    def test_leaving_tie_keeps_row_mates(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        # Arrange
        ids = _plant(project_engine, [["c2", "x1"], ["c1"], ["B"], ["X"], ["Root"]])

        # Act
        core.move_branch(project_engine, ids["x1"], core.Placement.BELOW, ids["c1"])

        # Assert
        assert _rows(project_engine) == [["c2"], ["c1"], ["x1"], ["B"], ["X"], ["Root"]]

    def test_lift_keeps_ties(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, [["x1"], ["c1", "c2"], ["B"], ["X"], ["Root"]])

        # Act
        core.move_branch(project_engine, ids["B"], core.Placement.ABOVE, ids["x1"])

        # Assert
        assert _rows(project_engine) == [["c1", "c2"], ["B"], ["x1"], ["X"], ["Root"]]

    def test_lift_leaves_row_mates(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, [["c2"], ["c1", "x1"], ["B"], ["X"], ["Root"]])

        # Act
        core.move_branch(project_engine, ids["B"], core.Placement.ABOVE, ids["c2"])

        # Assert
        assert _rows(project_engine) == [["c2"], ["c1"], ["B"], ["x1"], ["X"], ["Root"]]

    def test_lift_grandchild(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(
            project_engine,
            [["c2"], ["x1"], ["g"], ["c1"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "g": "c1"},
        )

        # Act
        core.move_branch(project_engine, ids["B"], core.Placement.ABOVE, ids["c2"])

        # Assert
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
        # Arrange: x1 sits between B's children; moving B up past y lifts nothing
        ids = _plant(
            project_engine,
            [["c2"], ["x1"], ["c1"], ["y"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "y": "X"},
        )

        # Act
        core.move_branch(project_engine, ids["B"], core.Placement.ABOVE, ids["y"])

        # Assert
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
        # Arrange
        ids = _plant(project_engine, [["c2"], ["c1"], ["B"], ["x1"], ["X"], ["Root"]])

        # Act
        core.move_branch(project_engine, ids["B"], core.Placement.TIE, ids["X"])

        # Assert
        assert _rows(project_engine) == [["c2"], ["c1"], ["x1"], ["B", "X"], ["Root"]]

    @pytest.mark.parametrize(
        ("placement", "target"),
        [
            pytest.param("below", "B", id="below_parent"),
            pytest.param("tie", "B", id="tie_with_parent"),
            pytest.param("tie", "Root", id="tie_with_grandparent"),
        ],
    )
    def test_parent_clamp(
        self, project_engine: sqlalchemy.Engine, placement: str, target: str
    ) -> None:
        # Arrange
        ids = _plant(project_engine, [["c1"], ["c2"], ["x1"], ["B"], ["X"], ["Root"]])

        # Act
        result = core.move_branch(
            project_engine, ids["c1"], core.Placement(placement), ids[target]
        )

        # Assert
        assert _rows(project_engine) == [["c2"], ["x1"], ["c1"], ["B"], ["X"], ["Root"]]
        assert result.message == f"placed directly above parent #{ids['B']}"

    @pytest.mark.parametrize("placement", ["above", "tie"])
    def test_done_clamp(
        self, project_engine: sqlalchemy.Engine, placement: str
    ) -> None:
        # Arrange: done branches cannot be targets, so reach the done rows through t, a
        # to-do branch tied with the lowest done branch
        ids = _plant(
            project_engine,
            [["d1"], ["d2", "t"], ["c2"], ["x1"], ["c1"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "d1": "Root", "d2": "Root", "t": "Root"},
        )
        _update(project_engine, "d1", status=models.Status.DONE)
        _update(project_engine, "d2", status=models.Status.DONE)

        # Act
        result = core.move_branch(
            project_engine, ids["c1"], core.Placement(placement), ids["t"]
        )

        # Assert
        assert _rows(project_engine) == [
            ["d1"],
            ["d2", "t"],
            ["c1"],
            ["c2"],
            ["x1"],
            ["B"],
            ["X"],
            ["Root"],
        ]
        assert result.message == "placed directly below the done branches"

    def test_tie_just_below_done_is_not_clamped(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        # Arrange
        ids = _plant(
            project_engine,
            [["d"], ["c2"], ["x1"], ["c1"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "d": "Root"},
        )
        _update(project_engine, "d", status=models.Status.DONE)

        # Act
        result = core.move_branch(
            project_engine, ids["x1"], core.Placement.TIE, ids["c2"]
        )

        # Assert
        assert _rows(project_engine) == [
            ["d"],
            ["c2", "x1"],
            ["c1"],
            ["B"],
            ["X"],
            ["Root"],
        ]
        assert result.message is None

    def test_done_ranks_untouched(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(
            project_engine,
            [["d1", "d2"], ["d3"], ["c2"], ["x1"], ["c1"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "d1": "Root", "d2": "Root", "d3": "Root"},
        )
        for title in ("d1", "d2", "d3"):
            _update(project_engine, title, status=models.Status.DONE)

        # Act
        core.move_branch(project_engine, ids["X"], core.Placement.ABOVE, ids["c2"])

        # Assert
        assert _rows(project_engine)[:2] == [["d1", "d2"], ["d3"]]

    def test_doing_branch_moves(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "c2", status=models.Status.DOING)

        # Act
        core.move_branch(project_engine, ids["c2"], core.Placement.BELOW, ids["x1"])

        # Assert
        assert _rows(project_engine) == [["x1"], ["c2"], ["c1"], ["B"], ["X"], ["Root"]]

    def test_hidden_branches_untouched(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "X", pruned_at=datetime.datetime(2026, 11, 23))
        before = _all_ranks(project_engine)

        # Act
        core.move_branch(project_engine, ids["B"], core.Placement.ABOVE, ids["c2"])

        # Assert
        after = _all_ranks(project_engine)
        assert (after["X"], after["x1"]) == (before["X"], before["x1"])
        assert _rows(project_engine) == [["c2"], ["c1"], ["B"], ["Root"]]

    def test_no_change_is_fine(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)

        # Act
        result = core.move_branch(
            project_engine, ids["x1"], core.Placement.BELOW, ids["c2"]
        )

        # Assert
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
        # Arrange
        ids = _plant(
            project_engine,
            [["d"], ["h"], ["c2"], ["x1"], ["c1"], ["B"], ["X", "P"], ["Root"]],
            {**_BRANCHES, "d": "Root", "P": "Root", "h": "P"},
        )
        _update(project_engine, "d", status=models.Status.DONE)
        _update(project_engine, "P", pruned_at=datetime.datetime(2026, 11, 23))
        ids["missing"] = 999
        before = _all_ranks(project_engine)

        # Act / Assert
        with pytest.raises(error):
            core.move_branch(
                project_engine, ids[branch], core.Placement.ABOVE, ids[target]
            )
        assert _all_ranks(project_engine) == before


class TestStepBranch:
    @pytest.mark.parametrize(
        ("branch", "direction", "expected"),
        [
            pytest.param(
                "x1", "up", [["x1"], ["c2"], ["c1"], ["B"], ["X"], ["Root"]], id="up"
            ),
            pytest.param(
                "c2",
                "down",
                [["x1"], ["c2"], ["c1"], ["B"], ["X"], ["Root"]],
                id="down",
            ),
            pytest.param(
                "x1",
                "tie-up",
                [["c2", "x1"], ["c1"], ["B"], ["X"], ["Root"]],
                id="tie_up",
            ),
        ],
    )
    def test_happy_path(
        self,
        project_engine: sqlalchemy.Engine,
        branch: str,
        direction: str,
        expected: list[list[str]],
    ) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)

        # Act
        result = core.step_branch(
            project_engine, ids[branch], core.Direction(direction)
        )

        # Assert
        assert _rows(project_engine) == expected
        assert result.message is None

    def test_up_from_tie(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, [["c2", "x1"], ["c1"], ["B"], ["X"], ["Root"]])

        # Act
        core.step_branch(project_engine, ids["c1"], core.Direction.UP)

        # Assert
        assert _rows(project_engine) == [["c1"], ["c2", "x1"], ["B"], ["X"], ["Root"]]

    @pytest.mark.parametrize("direction", ["up", "tie-up"])
    def test_top_edge(self, project_engine: sqlalchemy.Engine, direction: str) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)

        # Act
        result = core.step_branch(project_engine, ids["c2"], core.Direction(direction))

        # Assert
        assert _rows(project_engine) == _ROWS
        assert result.message == "already at the top"

    def test_done_rows_are_the_top(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(
            project_engine,
            [["d"], ["c2"], ["x1"], ["c1"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "d": "Root"},
        )
        _update(project_engine, "d", status=models.Status.DONE)

        # Act
        result = core.step_branch(project_engine, ids["c2"], core.Direction.UP)

        # Assert
        assert result.message == "already at the top"
        assert _rows(project_engine)[:2] == [["d"], ["c2"]]

    def test_down_onto_parent_is_clamped(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)

        # Act
        result = core.step_branch(project_engine, ids["c1"], core.Direction.DOWN)

        # Assert
        assert _rows(project_engine) == _ROWS
        assert result.message == f"placed directly above parent #{ids['B']}"

    @pytest.mark.parametrize(
        ("branch", "error"),
        [
            pytest.param("missing", core.BranchNotFoundError, id="missing"),
            pytest.param("P", core.BranchPrunedError, id="pruned"),
            pytest.param("d", core.DoneBranchMoveError, id="done"),
            pytest.param("Root", core.TrunkMoveError, id="trunk"),
        ],
    )
    def test_refusals(
        self, project_engine: sqlalchemy.Engine, branch: str, error: type[Exception]
    ) -> None:
        # Arrange
        ids = _plant(
            project_engine,
            [["d"], ["c2"], ["x1"], ["c1"], ["B"], ["X", "P"], ["Root"]],
            {**_BRANCHES, "d": "Root", "P": "Root"},
        )
        _update(project_engine, "d", status=models.Status.DONE)
        _update(project_engine, "P", pruned_at=datetime.datetime(2026, 11, 23))
        ids["missing"] = 999
        before = _all_ranks(project_engine)

        # Act / Assert
        with pytest.raises(error):
            core.step_branch(project_engine, ids[branch], core.Direction.UP)
        assert _all_ranks(project_engine) == before


class TestStepBranchSkipsOwnDescendants:
    @pytest.mark.parametrize(
        ("direction", "expected"),
        [
            pytest.param(
                "up", [["c2"], ["c1"], ["B"], ["x1"], ["X"], ["Root"]], id="up"
            ),
            pytest.param(
                "tie-up", [["c2"], ["c1"], ["B", "x1"], ["X"], ["Root"]], id="tie_up"
            ),
        ],
    )
    def test_happy_path(
        self,
        project_engine: sqlalchemy.Engine,
        direction: str,
        expected: list[list[str]],
    ) -> None:
        # Arrange: the row directly above B holds only its child c1
        ids = _plant(project_engine, _ROWS)

        # Act
        result = core.step_branch(project_engine, ids["B"], core.Direction(direction))

        # Assert
        assert _rows(project_engine) == expected
        assert result.message is None

    def test_only_descendants_above_is_top(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        # Arrange
        ids = _plant(project_engine, [["c2"], ["c1"], ["B"], ["x1"], ["X"], ["Root"]])

        # Act
        result = core.step_branch(project_engine, ids["B"], core.Direction.UP)

        # Assert
        assert result.message == "already at the top"
        assert _rows(project_engine) == [["c2"], ["c1"], ["B"], ["x1"], ["X"], ["Root"]]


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


class TestStatusChange:
    def test_token_is_stable(self) -> None:
        # Arrange
        change = core.StatusChange(3, DOING, True, (1, 2), (7,))

        # Act
        token = change.token

        # Assert
        assert token == core.StatusChange(3, DOING, True, (1, 2), (7,)).token
        assert len(token) == 8
        assert token != core.StatusChange(3, DOING, True, (1, 2), (9,)).token

    def test_summary(self) -> None:
        # Arrange / Act / Assert
        assert (
            core.StatusChange(3, DOING, True, (1, 2), (7, 9)).summary
            == "#3 moves to top priority; #1, #2 now doing; #7, #9 back to todo"
        )
        assert (
            core.StatusChange(3, DONE, True, (), ()).summary
            == "#3 moves below the done branches"
        )

    @pytest.mark.parametrize(
        ("change", "expected"),
        [
            pytest.param(core.StatusChange(3, DOING, True, (), ()), True, id="moves"),
            pytest.param(
                core.StatusChange(3, DOING, False, (), (7,)), True, id="demotes"
            ),
            pytest.param(
                core.StatusChange(3, DOING, False, (1,), ()), False, id="neither"
            ),
            pytest.param(
                core.StatusChange(3, TODO, True, (), ()), False, id="todo_moves"
            ),
        ],
    )
    def test_needs_confirm(self, change: core.StatusChange, expected: bool) -> None:
        # Arrange / Act / Assert
        assert change.needs_confirm is expected


class TestSetStatus:
    """``_ROWS``: c2, x1, c1, B, X, Root (B: c1, c2; X: x1)."""

    def test_happy_path(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        with pytest.raises(core.ConfirmationNeededError) as error:
            core.set_status(project_engine, ids["x1"], DOING)
        assert error.value.change == core.StatusChange(
            ids["x1"], DOING, True, tuple(sorted((ids["X"], ids["Root"]))), ()
        )
        assert _rows(project_engine) == _ROWS

        # Act
        core.set_status(
            project_engine, ids["x1"], DOING, confirmed=error.value.change.token
        )

        # Assert
        assert _rows(project_engine) == [["x1"], ["c2"], ["c1"], ["B"], ["X"], ["Root"]]
        statuses = _statuses(project_engine)
        assert [statuses[t] for t in ("x1", "X", "Root", "c2", "B")] == [
            DOING,
            DOING,
            DOING,
            TODO,
            TODO,
        ]

    def test_already_top_no_confirm(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)

        # Act
        change = core.set_status(project_engine, ids["c2"], DOING)

        # Assert
        assert change == core.StatusChange(
            ids["c2"], DOING, False, tuple(sorted((ids["B"], ids["Root"]))), ()
        )
        assert _rows(project_engine) == _ROWS
        assert _statuses(project_engine)["c2"] is DOING

    def test_tie_counts_as_top(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, [["c2", "x1"], ["c1"], ["B"], ["X"], ["Root"]])

        # Act
        change = core.set_status(project_engine, ids["x1"], DOING)

        # Assert
        assert change.moves is False
        assert _rows(project_engine) == [["c2", "x1"], ["c1"], ["B"], ["X"], ["Root"]]

    def test_own_descendants_above_count_as_top(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        # Arrange
        rows = [["c2"], ["c1"], ["B"], ["x1"], ["X"], ["Root"]]
        ids = _plant(project_engine, rows)

        # Act
        change = core.set_status(project_engine, ids["B"], DOING)

        # Assert
        assert change.moves is False
        assert _rows(project_engine) == rows

    def test_demotes_other_focus(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "c2", "B", "Root")
        with pytest.raises(core.ConfirmationNeededError) as error:
            core.set_status(project_engine, ids["x1"], DOING)

        # Act
        change = core.set_status(
            project_engine, ids["x1"], DOING, confirmed=error.value.change.token
        )

        # Assert
        assert change.demoted == tuple(sorted((ids["B"], ids["c2"])))
        assert change.promoted == (ids["X"],)
        statuses = _statuses(project_engine)
        assert [statuses[t] for t in ("Root", "X", "x1", "B", "c2")] == [
            DOING,
            DOING,
            DOING,
            TODO,
            TODO,
        ]

    def test_keeps_own_subtree_doing(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "c2")
        with pytest.raises(core.ConfirmationNeededError) as error:
            core.set_status(project_engine, ids["B"], DOING)

        # Act
        change = core.set_status(
            project_engine, ids["B"], DOING, confirmed=error.value.change.token
        )

        # Assert
        assert change.demoted == ()
        assert _statuses(project_engine)["c2"] is DOING

    def test_stale_token(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)

        # Act / Assert
        with pytest.raises(core.ConfirmationNeededError):
            core.set_status(project_engine, ids["x1"], DOING, confirmed="00000000")
        assert _rows(project_engine) == _ROWS
        assert set(_statuses(project_engine).values()) == {TODO}

    def test_done_leaves_tie(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(
            project_engine,
            [["d"], ["c2", "x1"], ["c1"], ["B"], ["X"], ["Root"]],
            {**_BRANCHES, "d": "Root"},
        )
        _set_statuses(project_engine, DONE, "d")

        # Act
        change = core.set_status(project_engine, ids["c2"], DONE)

        # Assert
        assert change == core.StatusChange(ids["c2"], DONE, True, (), ())
        assert _rows(project_engine) == [
            ["d"],
            ["c2"],
            ["x1"],
            ["c1"],
            ["B"],
            ["X"],
            ["Root"],
        ]
        assert _statuses(project_engine)["c2"] is DONE

    def test_done_already_in_place(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)

        # Act
        change = core.set_status(project_engine, ids["c2"], DONE)

        # Assert
        assert change.moves is False
        assert _rows(project_engine) == _ROWS

    def test_done_refuses_open_children(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)

        # Act / Assert
        with pytest.raises(core.OpenChildrenError) as error:
            core.set_status(project_engine, ids["B"], DONE)
        assert (
            str(error.value)
            == f"branch {ids['B']} has open sub-branches #{ids['c1']}, #{ids['c2']}"
        )
        assert _statuses(project_engine)["B"] is TODO

    def test_reopen(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(
            project_engine,
            [["d1"], ["d2"], *_ROWS],
            {**_BRANCHES, "d1": "Root", "d2": "Root"},
        )
        _set_statuses(project_engine, DONE, "d1", "d2")

        # Act
        change = core.set_status(project_engine, ids["d1"], TODO)

        # Assert
        assert change == core.StatusChange(ids["d1"], TODO, True, (), ())
        assert _rows(project_engine) == [["d2"], ["d1"], *_ROWS]
        assert _statuses(project_engine)["d1"] is TODO

    def test_reopen_refuses_done_parent(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        # Arrange
        ids = _plant(
            project_engine,
            [["dc"], ["d"], *_ROWS],
            {**_BRANCHES, "d": "Root", "dc": "d"},
        )
        _set_statuses(project_engine, DONE, "d", "dc")

        # Act / Assert
        with pytest.raises(core.BranchDoneError):
            core.set_status(project_engine, ids["dc"], TODO)
        assert _statuses(project_engine)["dc"] is DONE

    def test_doing_to_todo(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "c2", "B", "Root")

        # Act
        change = core.set_status(project_engine, ids["B"], TODO)

        # Assert
        assert change == core.StatusChange(ids["B"], TODO, False, (), (ids["c2"],))
        statuses = _statuses(project_engine)
        assert [statuses[t] for t in ("Root", "B", "c2")] == [DOING, TODO, TODO]
        assert _rows(project_engine) == _ROWS

    def test_trunk_never_moves(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, [["d"], *_ROWS], {**_BRANCHES, "d": "Root"})
        _set_statuses(project_engine, DONE, "d")

        # Act
        change = core.set_status(project_engine, ids["Root"], DOING)

        # Assert
        assert change.moves is False
        assert _rows(project_engine) == [["d"], *_ROWS]
        with pytest.raises(core.OpenChildrenError):
            core.set_status(project_engine, ids["Root"], DONE)

    def test_pruned_ignored(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        _set_statuses(project_engine, DOING, "x1")
        _update(project_engine, "x1", pruned_at=datetime.datetime(2026, 11, 23))
        _update(project_engine, "c1", pruned_at=datetime.datetime(2026, 11, 23))

        # Act
        change = core.set_status(project_engine, ids["c2"], DOING)
        core.set_status(project_engine, ids["c2"], DONE)
        core.set_status(project_engine, ids["B"], DONE)

        # Assert
        assert change.demoted == ()
        assert _statuses(project_engine)["B"] is DONE

    def test_same_status_noop(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)

        # Act
        change = core.set_status(project_engine, ids["c2"], TODO)

        # Assert
        assert change == core.StatusChange(ids["c2"], TODO, False, (), ())
        assert _rows(project_engine) == _ROWS

    def test_refusals(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "x1", pruned_at=datetime.datetime(2026, 11, 23))

        # Act / Assert
        with pytest.raises(core.BranchNotFoundError):
            core.set_status(project_engine, 999, DONE)
        with pytest.raises(core.BranchPrunedError):
            core.set_status(project_engine, ids["x1"], DONE)


class TestPrune:
    def test_token_is_stable(self) -> None:
        # Arrange
        prune = core.Prune(4, (5, 6))

        # Act
        token = prune.token

        # Assert
        assert token == core.Prune(4, (5, 6)).token
        assert len(token) == 8
        assert token != core.Prune(4, (5,)).token

    @pytest.mark.parametrize(
        ("prune", "expected"),
        [
            pytest.param(core.Prune(4, ()), "prunes #4", id="leaf"),
            pytest.param(
                core.Prune(4, (5, 6)),
                "prunes #4 and sub-branches #5, #6",
                id="subtree",
            ),
        ],
    )
    def test_summary(self, prune: core.Prune, expected: str) -> None:
        # Arrange / Act / Assert
        assert prune.summary == expected


class TestPruneBranch:
    """``_ROWS``: c2, x1, c1, B, X, Root (B: c1, c2; X: x1)."""

    def test_happy_path(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        with pytest.raises(core.PruneConfirmationNeededError) as error:
            core.prune_branch(project_engine, ids["B"])
        expected = core.Prune(ids["B"], tuple(sorted((ids["c1"], ids["c2"]))))
        assert error.value.prune == expected
        assert _rows(project_engine) == _ROWS

        # Act
        prune = core.prune_branch(
            project_engine, ids["B"], confirmed=error.value.prune.token
        )

        # Assert
        assert prune == expected
        assert _rows(project_engine) == [["x1"], ["X"], ["Root"]]
        pruned = {goal.title for goal in _goals(project_engine) if goal.pruned_at}
        assert pruned == {"B"}

    def test_stale_token_after_new_child(
        self, project_engine: sqlalchemy.Engine
    ) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        token = core.Prune(ids["X"], (ids["x1"],)).token
        core.create_branch(project_engine, ids["X"], "x2")

        # Act / Assert
        with pytest.raises(core.PruneConfirmationNeededError):
            core.prune_branch(project_engine, ids["X"], confirmed=token)
        assert "X" in {node.title for node in core.tree_nodes(project_engine)}

    def test_done_branch(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "c1", status=DONE)

        # Act
        core.prune_branch(
            project_engine, ids["c1"], confirmed=core.Prune(ids["c1"], ()).token
        )

        # Assert
        assert "c1" not in {node.title for node in core.tree_nodes(project_engine)}

    def test_keeps_statuses_and_ranks(self, project_engine: sqlalchemy.Engine) -> None:
        # Arrange
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "x1", status=DOING)
        _update(project_engine, "X", status=DOING)
        _update(project_engine, "Root", status=DOING)
        statuses = _statuses(project_engine)
        ranks = _all_ranks(project_engine)

        # Act
        core.prune_branch(
            project_engine, ids["x1"], confirmed=core.Prune(ids["x1"], ()).token
        )

        # Assert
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
        # Arrange
        ids = _plant(project_engine, _ROWS)
        _update(project_engine, "X", pruned_at=datetime.datetime(2026, 11, 23))
        before = {goal.title: goal.pruned_at for goal in _goals(project_engine)}
        branch_id = 999 if title is None else ids[title]

        # Act / Assert
        with pytest.raises(error):
            core.prune_branch(project_engine, branch_id, confirmed="00000000")
        after = {goal.title: goal.pruned_at for goal in _goals(project_engine)}
        assert after == before
