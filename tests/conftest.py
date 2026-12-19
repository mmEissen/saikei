import collections.abc
import contextlib
import functools
import pathlib
import shutil
import tempfile
import threading
import time

import playwright.sync_api
import pytest
import sqlalchemy
import syrupy.assertion
import syrupy.extensions.single_file
import werkzeug.serving

from saikei import core, db, models, proposals, web


class HTMLSnapshotExtension(syrupy.extensions.single_file.SingleFileSnapshotExtension):
    """Stores each snapshot as a viewable .html file."""

    file_extension = "html"
    _write_mode = syrupy.extensions.single_file.WriteMode.TEXT


@pytest.fixture
def html_snapshot(
    snapshot: syrupy.assertion.SnapshotAssertion,
) -> syrupy.assertion.SnapshotAssertion:
    return snapshot.use_extension(HTMLSnapshotExtension)


def wait_for(predicate: collections.abc.Callable[[], bool], seconds: float = 5) -> bool:
    """Poll until ``predicate`` holds; False if it still does not after ``seconds``.

    Tests wait on conditions, never for a fixed time: the only sleep in the tests.
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)  # noqa: TID251
    return predicate()


@pytest.fixture(autouse=True)
def outside_claude_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)


@pytest.fixture(autouse=True)
def no_fixed_browser_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fixed waits slow the suite and still race: wait on a condition (``expect``)."""

    def fail(self: playwright.sync_api.Page, timeout: float) -> None:
        raise AssertionError(
            "page.wait_for_timeout is banned in tests: wait on a condition"
        )

    monkeypatch.setattr(playwright.sync_api.Page, "wait_for_timeout", fail)


_TEMPLATES = tempfile.TemporaryDirectory(prefix="saikei-templates-")


@functools.cache
def _template(branches: tuple[tuple[int, str], ...]) -> pathlib.Path:
    """The ``.bonsai`` folder of a project built once per process for ``branches``."""
    folder = pathlib.Path(tempfile.mkdtemp(dir=_TEMPLATES.name))
    core.init_project(folder, "Root")
    engine = core.open_project(folder)
    for parent_id, title in branches:
        core.create_branch(engine, parent_id, title)
    with engine.connect() as connection:
        # Fold the WAL into the main file so copying the file copies everything.
        connection.exec_driver_sql("PRAGMA journal_mode=DELETE")
    engine.dispose()
    return folder / db.DATABASE_PATH.parent


def make_project(folder: pathlib.Path, *branches: tuple[int, str]) -> pathlib.Path:
    """Project with root "Root" (id 1) and the given (parent_id, title) branches (ids 2, 3, ...).

    Copied from a template built once per process: migrating and creating branches
    for every test was the biggest share of the suite's time.
    """
    shutil.copytree(_template(branches), folder / db.DATABASE_PATH.parent)
    return folder / db.DATABASE_PATH


@pytest.fixture
def database(tmp_path: pathlib.Path) -> pathlib.Path:
    """Root (1) with A (2) and B (3) under it, and C (4) under A."""
    return make_project(tmp_path, (1, "A"), (1, "B"), (2, "C"))


@pytest.fixture(scope="session")
def base_url() -> None:
    """No base URL: tests go to ``live_url``.

    Replaces pytest-playwright 0.10's fallback, a session-scoped instance-method
    fixture that pytest 10 removes (PytestRemovedIn10Warning).
    """


@pytest.fixture
def fast_events(monkeypatch: pytest.MonkeyPatch) -> None:
    """Event streams notice database changes within 0.05s (default 0.5s)."""
    monkeypatch.setattr(web, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(web, "HEARTBEAT_SECONDS", 0.2)


@pytest.fixture
def live_url(
    database: pathlib.Path, fast_events: None
) -> collections.abc.Iterator[str]:
    """The web UI for ``database``, served on 127.0.0.1 from a background thread."""
    server = werkzeug.serving.make_server(
        "127.0.0.1", 0, web.create_app(database), threaded=True
    )
    # A short poll interval makes shutdown() return quickly (default 0.5s).
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}
    )
    thread.start()
    yield f"http://127.0.0.1:{server.port}"
    server.shutdown()
    thread.join()


def _answer_proposals(
    engine: sqlalchemy.Engine,
    answer: collections.abc.Callable[[sqlalchemy.Engine, int], object],
    stop: threading.Event,
) -> None:
    while not stop.wait(0.02):
        for proposal in proposals.pending(engine):
            answer(engine, proposal.id)


@contextlib.contextmanager
def answering(
    database: pathlib.Path,
    answer: collections.abc.Callable[[sqlalchemy.Engine, int], object],
) -> collections.abc.Generator[None]:
    """While the block runs, give every pending proposal in ``database`` to ``answer`` (as
    the user), as the person at the web UI would.

    The engine is opened here, not in the thread: alembic's upgrade in ``open_database`` is
    not thread-safe.
    """
    engine = db.open_database(database, actor=models.Actor.USER)
    stop = threading.Event()
    thread = threading.Thread(
        target=_answer_proposals, args=(engine, answer, stop), daemon=True
    )
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        engine.dispose()
