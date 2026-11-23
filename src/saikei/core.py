"""Shared actions. The CLI and the web UI both call these; neither holds logic of its own."""

import dataclasses
import os
import pathlib
import unicodedata

import sqlalchemy
import sqlalchemy.orm

import saikei
from saikei import db, layout, models


def version() -> str:
    """Return the installed saikei version."""
    return saikei.__version__


_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_local_host(host: str) -> bool:
    """Return whether serving on ``host`` keeps the web UI reachable only from this machine."""
    return host in _LOCAL_HOSTS


class InvalidTitleError(ValueError):
    """A goal title breaks the title rules."""


class EmptyTitleError(InvalidTitleError):
    """A goal title is empty or only whitespace."""

    def __init__(self) -> None:
        super().__init__("title must not be empty")


def _require_title(title: str) -> None:
    if not title.strip():
        raise EmptyTitleError
    # Titles are one line in every list and heading; a line break or tab would split or
    # misalign them. Control characters (category Cc) cover both, and terminal escapes.
    if any(unicodedata.category(character) == "Cc" for character in title):
        raise InvalidTitleError(
            "title must be a single line without tabs or control characters"
        )


class ProjectExistsError(Exception):
    """The folder already holds a project."""

    def __init__(self, folder: pathlib.Path) -> None:
        super().__init__(f"a bonsai project already exists in {folder}")


def init_project(folder: pathlib.Path, title: str, goal: str = "") -> pathlib.Path:
    """Start a project in ``folder``: create its database and root goal.

    The ``.bonsai`` folder gets a ``.gitignore`` so the database stays out of git.

    Returns
    -------
    pathlib.Path
        The new database file.

    Raises
    ------
    ProjectExistsError
        If ``folder`` already holds a project; nothing is changed.
    """
    _require_title(title)
    database = folder / db.DATABASE_PATH
    if database.exists():
        raise ProjectExistsError(folder)
    database.parent.mkdir(exist_ok=True)
    (database.parent / ".gitignore").write_text("*\n")
    # Build the database under a temporary name and move it into place only when complete:
    # a failed or interrupted init leaves no half-made project behind, and os.link refuses
    # to overwrite, so parallel inits cannot both succeed.
    building = database.with_name(f"{database.name}.init-{os.getpid()}")
    try:
        engine = db.open_database(building)
        try:
            with sqlalchemy.orm.Session(engine) as session:
                session.add(models.Branch(title=title, goal=goal, rank=0))
                session.commit()
            with engine.connect() as connection:
                # Fold the WAL into the main file so the file alone holds everything.
                connection.exec_driver_sql("PRAGMA journal_mode=DELETE")
        finally:
            engine.dispose()
        try:
            os.link(building, database)
        except FileExistsError as error:
            raise ProjectExistsError(folder) from error
    finally:
        for leftover in (
            building,
            *(building.with_name(building.name + s) for s in ("-wal", "-shm")),
        ):
            leftover.unlink(missing_ok=True)
    return database


def open_project(folder: pathlib.Path) -> sqlalchemy.Engine:
    """Open the nearest project at or above ``folder``, upgrading its database if needed.

    Raises
    ------
    db.ProjectNotFoundError
        If there is no project at or above ``folder``.
    """
    return db.open_database(db.find_database(folder))


class GoalNotFoundError(Exception):
    def __init__(self, goal_id: int) -> None:
        super().__init__(f"goal {goal_id} does not exist")


class GoalPrunedError(Exception):
    def __init__(self, goal_id: int) -> None:
        super().__init__(f"goal {goal_id} is pruned")


class GoalDoneError(Exception):
    def __init__(self, goal_id: int) -> None:
        super().__init__(
            f"goal {goal_id} is done; a done goal cannot get new sub-goals"
        )


def create_goal(
    engine: sqlalchemy.Engine, parent_id: int, title: str, goal: str = ""
) -> int:
    """Branch a new to-do sub-goal off ``parent_id`` and return its id.

    The new goal ranks directly above its parent: every goal ranked higher than the parent
    moves up one step, keeping their order and ties, and the new goal takes the freed step.

    Raises
    ------
    EmptyTitleError, GoalNotFoundError, GoalPrunedError, GoalDoneError
        Nothing is changed.
    """
    _require_title(title)
    with db.write_session(engine) as session:
        parent = session.get(models.Branch, parent_id)
        if parent is None:
            raise GoalNotFoundError(parent_id)
        if parent.pruned_at is not None:
            raise GoalPrunedError(parent_id)
        if parent.status is models.Status.DONE:
            raise GoalDoneError(parent_id)
        session.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.rank < parent.rank)
            .values(rank=models.Branch.rank - 1)
        )
        child = models.Branch(
            parent_id=parent_id, title=title, goal=goal, rank=parent.rank - 1
        )
        session.add(child)
        session.commit()
        return child.id


@dataclasses.dataclass(frozen=True)
class GoalView:
    """One line of the priority list. ``rank`` is renumbered over the listed goals: 0 is the
    highest priority, tied goals share a number."""

    rank: int
    id: int
    status: models.Status
    title: str
    parent_id: int | None


@dataclasses.dataclass(frozen=True)
class GoalRef:
    id: int
    title: str


@dataclasses.dataclass(frozen=True)
class GoalDetails:
    id: int
    title: str
    goal: str
    status: models.Status
    parent_id: int | None
    parent_title: str | None
    children: tuple[GoalRef, ...]
    """The goal's non-pruned children, highest priority first."""
    pruned: bool


def _by_priority() -> tuple[
    sqlalchemy.ColumnElement[int], sqlalchemy.ColumnElement[int]
]:
    return models.Branch.rank.asc(), models.Branch.id.asc()


def list_goals(engine: sqlalchemy.Engine, include_done: bool = False) -> list[GoalView]:
    """Return the goals to do and doing (and done with ``include_done``), highest priority
    first. Pruned goals are left out."""
    statuses = [models.Status.TODO, models.Status.DOING]
    if include_done:
        statuses.append(models.Status.DONE)
    query = (
        sqlalchemy.select(models.Branch)
        .where(models.Branch.pruned_at.is_(None), models.Branch.status.in_(statuses))
        .order_by(*_by_priority())
    )
    views: list[GoalView] = []
    with sqlalchemy.orm.Session(engine) as session:
        previous_rank: int | None = None
        shown_rank = -1
        for goal in session.scalars(query):
            if goal.rank != previous_rank:
                shown_rank += 1
                previous_rank = goal.rank
            views.append(
                GoalView(shown_rank, goal.id, goal.status, goal.title, goal.parent_id)
            )
    return views


def get_goal(engine: sqlalchemy.Engine, goal_id: int) -> GoalDetails:
    """Return one goal with its parent and children, whatever its status.

    Raises
    ------
    GoalNotFoundError
    """
    with sqlalchemy.orm.Session(engine) as session:
        goal = session.get(models.Branch, goal_id)
        if goal is None:
            raise GoalNotFoundError(goal_id)
        parent = (
            None
            if goal.parent_id is None
            else session.get(models.Branch, goal.parent_id)
        )
        children = session.execute(
            sqlalchemy.select(models.Branch.id, models.Branch.title)
            .where(
                models.Branch.parent_id == goal_id, models.Branch.pruned_at.is_(None)
            )
            .order_by(*_by_priority())
        )
        return GoalDetails(
            id=goal.id,
            title=goal.title,
            goal=goal.goal,
            status=goal.status,
            parent_id=goal.parent_id,
            parent_title=None if parent is None else parent.title,
            children=tuple(GoalRef(id=row.id, title=row.title) for row in children),
            pruned=goal.pruned_at is not None,
        )


def tree_nodes(engine: sqlalchemy.Engine) -> list[layout.Node]:
    """Return the goals to draw in the tree: all statuses, without pruned goals and anything
    below them, highest priority first."""
    with sqlalchemy.orm.Session(engine) as session:
        goals = {
            goal.id: goal for goal in session.scalars(sqlalchemy.select(models.Branch))
        }
    visible: dict[int, bool] = {}

    def is_visible(goal_id: int) -> bool:
        if goal_id not in visible:
            goal = goals.get(goal_id)
            if goal is None or goal.pruned_at is not None:
                visible[goal_id] = False
            else:
                visible[goal_id] = goal.parent_id is None or is_visible(goal.parent_id)
        return visible[goal_id]

    return [
        layout.Node(
            id=g.id, parent_id=g.parent_id, title=g.title, status=g.status, rank=g.rank
        )
        for g in sorted(goals.values(), key=lambda g: (g.rank, g.id))
        if is_visible(g.id)
    ]


def edit_title(engine: sqlalchemy.Engine, goal_id: int, title: str) -> None:
    """Change a goal's title. Same rules as creating: not empty, a single line.

    Raises
    ------
    EmptyTitleError, InvalidTitleError, GoalNotFoundError, GoalPrunedError
        Nothing is changed.
    """
    _require_title(title)
    with db.write_session(engine) as session:
        _editable_goal(session, goal_id).title = title
        session.commit()


def edit_goal(engine: sqlalchemy.Engine, goal_id: int, goal: str) -> None:
    """Change a goal's root goal text (any text, including empty).

    Raises
    ------
    GoalNotFoundError, GoalPrunedError
        Nothing is changed.
    """
    with db.write_session(engine) as session:
        _editable_goal(session, goal_id).goal = goal
        session.commit()


def _editable_goal(session: sqlalchemy.orm.Session, goal_id: int) -> models.Branch:
    goal = session.get(models.Branch, goal_id)
    if goal is None:
        raise GoalNotFoundError(goal_id)
    if goal.pruned_at is not None:
        raise GoalPrunedError(goal_id)
    return goal
