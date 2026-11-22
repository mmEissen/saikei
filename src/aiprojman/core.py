"""Shared actions. The CLI and the web UI both call these; neither holds logic of its own."""

import os
import pathlib

import sqlalchemy
import sqlalchemy.orm

import aiprojman
from aiprojman import db, models


def version() -> str:
    """Return the installed aiprojman version."""
    return aiprojman.__version__


_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_local_host(host: str) -> bool:
    """Return whether serving on ``host`` keeps the web UI reachable only from this machine."""
    return host in _LOCAL_HOSTS


class EmptyTitleError(ValueError):
    """A goal title is empty or only whitespace."""

    def __init__(self) -> None:
        super().__init__("title must not be empty")


def _require_title(title: str) -> None:
    if not title.strip():
        raise EmptyTitleError


class ProjectExistsError(Exception):
    """The folder already holds a project."""

    def __init__(self, folder: pathlib.Path) -> None:
        super().__init__(f"an aiprojman project already exists in {folder}")


def init_project(folder: pathlib.Path, title: str, goal: str = "") -> pathlib.Path:
    """Start a project in ``folder``: create its database and root goal.

    The ``.aiprojman`` folder gets a ``.gitignore`` so the database stays out of git.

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
                session.add(models.Goal(title=title, goal=goal, rank=0))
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
    with sqlalchemy.orm.Session(engine) as session:
        parent = session.get(models.Goal, parent_id)
        if parent is None:
            raise GoalNotFoundError(parent_id)
        if parent.pruned_at is not None:
            raise GoalPrunedError(parent_id)
        if parent.status is models.Status.DONE:
            raise GoalDoneError(parent_id)
        session.execute(
            sqlalchemy.update(models.Goal)
            .where(models.Goal.rank < parent.rank)
            .values(rank=models.Goal.rank - 1)
        )
        child = models.Goal(
            parent_id=parent_id, title=title, goal=goal, rank=parent.rank - 1
        )
        session.add(child)
        session.commit()
        return child.id
