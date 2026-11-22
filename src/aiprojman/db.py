"""Finding, opening, and upgrading a project's database."""

import pathlib
import sqlite3

import alembic.command
import alembic.config
import sqlalchemy
import sqlalchemy.event

DATABASE_PATH = pathlib.PurePath(".aiprojman", "aiprojman.db")


class ProjectNotFoundError(Exception):
    """No folder from the start folder upwards contains a project database."""

    def __init__(self, start: pathlib.Path) -> None:
        super().__init__(f"no aiprojman project found in {start} or any parent folder")


def find_database(start: pathlib.Path) -> pathlib.Path:
    """Return the absolute path of the nearest project database at or above ``start``.

    Raises
    ------
    ProjectNotFoundError
        If neither ``start`` nor any of its parent folders contains one.
    """
    folder = start.resolve()
    if folder.is_file():
        folder = folder.parent
    for candidate in (folder, *folder.parents):
        database = candidate / DATABASE_PATH
        if database.is_file():
            return database
    raise ProjectNotFoundError(start)


def alembic_config(engine: sqlalchemy.Engine) -> alembic.config.Config:
    """Return an Alembic config that migrates ``engine`` with the migrations shipped in this package."""
    config = alembic.config.Config()
    config.set_main_option("script_location", "aiprojman:migrations")
    config.attributes["engine"] = engine
    return config


def _set_pragmas(dbapi_connection: sqlite3.Connection, _record: object) -> None:
    # WAL and a busy timeout let the CLI and the web UI use the file at the same time.
    dbapi_connection.execute("PRAGMA journal_mode=WAL")
    dbapi_connection.execute("PRAGMA busy_timeout=5000")
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


def open_database(path: pathlib.Path) -> sqlalchemy.Engine:
    """Open the database at ``path``, creating the file if missing, and upgrade it to the latest schema."""
    engine = sqlalchemy.create_engine(f"sqlite:///{path}")
    sqlalchemy.event.listen(engine, "connect", _set_pragmas)
    alembic.command.upgrade(alembic_config(engine), "head")
    return engine
