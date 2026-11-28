"""Finding, opening, and upgrading a project's database."""

import collections.abc
import contextlib
import contextvars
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
    history as one step named ``label``."""
    with locked_session(engine) as session:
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

    Each commit first moves running agent turns to the current focus (``spans.follow_focus``).
    """
    with sqlalchemy.orm.Session(engine) as session:
        sqlalchemy.event.listen(session, "before_commit", spans.follow_focus)
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        hooks = _guard.get()
        if hooks is not None:
            _guard.set(None)
            check, before_commit = hooks
            check(session)
            sqlalchemy.event.listen(session, "before_commit", before_commit)
        if _dry_run.get():
            sqlalchemy.event.listen(session, "before_commit", _refuse_commit)
        yield session


class DryRunCommit(Exception):
    """A commit inside ``dry_run``: everything before it passed; the session rolls back."""


_Hook = collections.abc.Callable[[sqlalchemy.orm.Session], None]
_dry_run: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "dry_run", default=False
)
_guard: contextvars.ContextVar[tuple[_Hook, _Hook] | None] = contextvars.ContextVar(
    "guard", default=None
)


def _refuse_commit(session: sqlalchemy.orm.Session) -> None:
    session.flush()
    raise DryRunCommit


@contextlib.contextmanager
def dry_run() -> collections.abc.Generator[None]:
    """Run writes without keeping them: every locked session opened inside flushes, then
    raises ``DryRunCommit`` at its commit and rolls back. Errors raised before the commit
    (validation) come through unchanged."""
    token = _dry_run.set(True)
    try:
        yield
    finally:
        _dry_run.reset(token)


@contextlib.contextmanager
def guarded(check: _Hook, before_commit: _Hook) -> collections.abc.Generator[None]:
    """Hook the first locked session opened inside: ``check`` runs right after it takes the
    write lock (raise to refuse; nothing is written), ``before_commit`` before its commit,
    so both see the same database state as the write between them."""
    token = _guard.set((check, before_commit))
    try:
        yield
    finally:
        _guard.reset(token)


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
