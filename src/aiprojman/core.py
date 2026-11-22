"""Shared actions. The CLI and the web UI both call these; neither holds logic of its own."""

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


class ProjectExistsError(Exception):
    """The folder already holds a project."""

    def __init__(self, folder: pathlib.Path) -> None:
        super().__init__(f"an aiprojman project already exists in {folder}")


def init_project(
    folder: pathlib.Path, title: str, description: str = ""
) -> pathlib.Path:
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
    database = folder / db.DATABASE_PATH
    if database.exists():
        raise ProjectExistsError(folder)
    database.parent.mkdir(exist_ok=True)
    (database.parent / ".gitignore").write_text("*\n")
    engine = db.open_database(database)
    try:
        with sqlalchemy.orm.Session(engine) as session:
            session.add(models.Goal(title=title, description=description, rank=0))
            session.commit()
    finally:
        engine.dispose()
    return database


def open_project(folder: pathlib.Path) -> sqlalchemy.Engine:
    """Open the nearest project at or above ``folder``, upgrading its database if needed.

    Raises
    ------
    db.ProjectNotFoundError
        If there is no project at or above ``folder``.
    """
    return db.open_database(db.find_database(folder))
