"""Finding, opening, and upgrading a project's database."""

import collections.abc
import contextlib
import contextvars
import os
import pathlib
import sqlite3
import time

import alembic.command
import alembic.config
import sqlalchemy
import sqlalchemy.event
import sqlalchemy.exc
import sqlalchemy.orm

from saikei import history, models, spans

DATABASE_PATH = pathlib.PurePath(".bonsai", "bonsai.db")
MEDIA_PATH = DATABASE_PATH.parent / "media"


class ProjectNotFoundError(Exception):
    """No folder from the start folder upwards contains a project database."""

    def __init__(self, start: pathlib.Path) -> None:
        super().__init__(f"no bonsai project found in {start} or any parent folder")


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
    config.set_main_option("script_location", "saikei:migrations")
    config.attributes["engine"] = engine
    return config


_LOCK_WAIT_SECONDS = 5.0


def _set_pragmas(dbapi_connection: sqlite3.Connection, _record: object) -> None:
    dbapi_connection.execute(f"PRAGMA busy_timeout={int(_LOCK_WAIT_SECONDS * 1000)}")
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


def _enable_wal(engine: sqlalchemy.Engine) -> None:
    # WAL lets the CLI and the web UI read while the other writes. The mode is stored in
    # the file, so it is set once per open. Switching needs an exclusive lock and SQLite
    # may report "locked" without waiting when another process is switching at the same
    # time (fresh file), so retry until the deadline.
    deadline = time.monotonic() + _LOCK_WAIT_SECONDS
    while True:
        try:
            with engine.connect() as connection:
                mode = connection.exec_driver_sql("PRAGMA journal_mode=WAL").scalar()
            if mode == "wal":
                return
        except sqlalchemy.exc.OperationalError as error:
            if "locked" not in str(error) or time.monotonic() > deadline:
                raise
        if time.monotonic() > deadline:
            raise RuntimeError(f"could not switch {engine.url.database} to WAL mode")
        time.sleep(0.05)


def open_database(
    path: pathlib.Path, *, actor: models.Actor = models.Actor.AGENT
) -> sqlalchemy.Engine:
    """Open the database at ``path``, creating the file if missing, and upgrade it to the latest schema.

    Writes through the engine are recorded in the history as ``actor``'s.
    """
    engine = sqlalchemy.create_engine(f"sqlite:///{path}")
    sqlalchemy.event.listen(engine, "connect", _set_pragmas)
    _enable_wal(engine)
    alembic.command.upgrade(alembic_config(engine), "head")
    return engine.execution_options(**history.actor_option(actor))


@contextlib.contextmanager
def write_session(
    engine: sqlalchemy.Engine, label: str
) -> collections.abc.Generator[sqlalchemy.orm.Session]:
    """Open a locked session (see ``locked_session``) whose commit is recorded in the undo
    history as one step named ``label``. Inside ``batch`` it joins the batch's session,
    which the batch records instead."""
    joined = _batch.get() is not None
    with locked_session(engine) as session:
        if not joined:
            history.track(session, label)
        yield session


@contextlib.contextmanager
def locked_session(
    engine: sqlalchemy.Engine,
) -> collections.abc.Generator[sqlalchemy.orm.Session]:
    """Open a session that holds the database's write lock from its first statement.

    Without it, SQLite takes the lock only at the first write, so values read before that
    may already be stale when the write happens (e.g. the CLI and UI changing ranks at the
    same time). Other writers wait (busy timeout) until the caller commits or leaves the block.

    Each commit first moves running agent turns to their session's branch (``spans.follow_claims``).

    Inside ``batch`` (same context) it yields the batch's session instead, whose ``commit``
    only flushes until the block ends: the batch's owner commits or rolls back.
    """
    outer = _batch.get()
    if outer is not None:
        saved = outer.__dict__.get("commit")
        outer.commit = outer.flush  # type: ignore[method-assign]
        try:
            yield outer
        finally:
            if saved is None:
                del outer.commit  # back to Session.commit
            else:
                outer.commit = saved  # type: ignore[method-assign]
        return
    with sqlalchemy.orm.Session(engine) as session:
        sqlalchemy.event.listen(session, "before_commit", spans.follow_claims)
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        yield session


_batch: contextvars.ContextVar[sqlalchemy.orm.Session | None] = contextvars.ContextVar(
    "batch", default=None
)


@contextlib.contextmanager
def batch(
    engine: sqlalchemy.Engine, label: str | None
) -> collections.abc.Generator[sqlalchemy.orm.Session]:
    """Run several writes in one locked session: every ``locked_session`` and
    ``write_session`` opened inside (same context) joins it, and their commits only flush.

    The caller commits; leaving the block without committing rolls everything back. With a
    ``label``, the commit is one undo step of that name; with ``None`` nothing is recorded
    (for checks that roll back, and for rows outside the history).
    """
    with locked_session(engine) as session:
        if label is not None:
            history.track(session, label)
        token = _batch.set(session)
        try:
            yield session
        finally:
            _batch.reset(token)


def data_version(watcher: sqlalchemy.Connection) -> int:
    """SQLite's ``data_version`` on ``watcher``: it changes when another connection commits."""
    version: int = watcher.exec_driver_sql("PRAGMA data_version").scalar_one()
    # Leave no read transaction open: inside one the version never changes.
    watcher.rollback()
    return version


def wait_for_commit(
    watcher: sqlalchemy.Connection,
    version: int,
    poll_seconds: float,
    *,
    timeout: float | None = None,
) -> int:
    """Block until another connection commits after ``data_version`` was ``version``, or
    ``timeout`` seconds pass; return the current version. Read the starting version
    before checking the state, so a commit between the check and the wait is not missed."""
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        time.sleep(poll_seconds)
        current = data_version(watcher)
        if current != version or (
            deadline is not None and time.monotonic() >= deadline
        ):
            return current


def process_alive(pid: int) -> bool:
    """Whether a process with this pid runs on this machine (the CLI and web UI share it)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # It exists, owned by another user.
    return True
