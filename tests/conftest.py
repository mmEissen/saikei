import collections.abc
import pathlib
import threading

import pytest
import syrupy.assertion
import syrupy.extensions.single_file
import werkzeug.serving

from saikei import core, web


class HTMLSnapshotExtension(syrupy.extensions.single_file.SingleFileSnapshotExtension):
    """Stores each snapshot as a viewable .html file."""

    file_extension = "html"
    _write_mode = syrupy.extensions.single_file.WriteMode.TEXT


@pytest.fixture
def html_snapshot(
    snapshot: syrupy.assertion.SnapshotAssertion,
) -> syrupy.assertion.SnapshotAssertion:
    return snapshot.use_extension(HTMLSnapshotExtension)


def make_project(folder: pathlib.Path, *branches: tuple[int, str]) -> pathlib.Path:
    """Project with root "Root" (id 1) and the given (parent_id, title) branches (ids 2, 3, ...)."""
    database = core.init_project(folder, "Root")
    engine = core.open_project(folder)
    for parent_id, title in branches:
        core.create_branch(engine, parent_id, title)
    engine.dispose()
    return database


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
