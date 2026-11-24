import collections.abc
import datetime
import html
import html.parser
import pathlib
import re
import threading
import time

import flask
import flask.testing
import pytest
import sqlalchemy
import sqlalchemy.orm
import syrupy.assertion

import saikei
from saikei import core, models, web


def _set(database: pathlib.Path, branch_id: int, **values: object) -> None:
    engine = core.open_project(database.parent.parent)
    with sqlalchemy.orm.Session(engine) as session:
        session.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id == branch_id)
            .values(**values)
        )
        session.commit()
    engine.dispose()


def _project(folder: pathlib.Path, *branches: tuple[int, str]) -> pathlib.Path:
    """Project with root "Root" (id 1) and the given (parent_id, title) branches (ids 2, 3, ...)."""
    database = core.init_project(folder, "Root")
    engine = core.open_project(folder)
    for parent_id, title in branches:
        core.create_branch(engine, parent_id, title)
    engine.dispose()
    return database


@pytest.fixture
def database(tmp_path: pathlib.Path) -> pathlib.Path:
    return _project(tmp_path, (1, "A"), (1, "B"), (2, "C"))


class _Texts(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.labels: list[str] = []
        self._text: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "text":
            self._text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "text" and self._text is not None:
            self.labels.append(" ".join("".join(self._text).split()))
            self._text = None

    def handle_data(self, data: str) -> None:
        if self._text is not None:
            self._text.append(data)


class TestTree:
    def test_happy_path(
        self, database: pathlib.Path, svg_snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.get("/tree")

        # Assert
        assert response.status_code == 200
        assert response.mimetype == "image/svg+xml"
        assert response.get_data(as_text=True) == svg_snapshot

    def test_labels_branches(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/tree").get_data(as_text=True)

        # Assert
        assert 'aria-label="Branch tree"' in body
        assert 'hx-get="/branches/1"' in body

    def test_ties(
        self, tmp_path: pathlib.Path, svg_snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        # Arrange
        database = _project(tmp_path, (1, "A"), (1, "B"), (1, "C"))
        _set(database, 2, rank=-5)
        _set(database, 3, rank=-5)

        # Act
        body = (
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        # Assert
        assert body == svg_snapshot

    def test_interleaving_branches(
        self, tmp_path: pathlib.Path, svg_snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        # Arrange: rows top to bottom D, F, E, A, B, Root — B's child F between A's children
        database = _project(tmp_path, (1, "A"), (1, "B"), (2, "D"), (2, "E"), (3, "F"))
        for branch_id, rank in {2: -3, 3: -2, 4: -6, 5: -4, 6: -5}.items():
            _set(database, branch_id, rank=rank)

        # Act
        body = (
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        # Assert
        assert body == svg_snapshot

    def test_statuses(
        self, database: pathlib.Path, svg_snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        # Arrange
        _set(database, 1, status=models.Status.DOING)
        _set(database, 2, status=models.Status.DOING)
        _set(database, 3, status=models.Status.DONE)

        # Act
        body = (
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        # Assert
        assert body == svg_snapshot

    def test_labels_carry_ids(self, database: pathlib.Path) -> None:
        # Arrange
        parser = _Texts()

        # Act
        parser.feed(
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        # Assert
        assert sorted(parser.labels) == ["A #2", "B #3", "C #4", "Root #1"]

    def test_escapes_titles(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        database = _project(tmp_path, (1, 'a<b & "c"'))

        # Act
        body = (
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        # Assert
        assert 'a&lt;b &amp; &#34;c&#34; <tspan class="id">#2</tspan>' in body
        assert "<b" not in body

    def test_hides_pruned_subtree(self, database: pathlib.Path) -> None:
        # Arrange
        _set(database, 2, pruned_at=sqlalchemy.func.now())
        parser = _Texts()

        # Act
        parser.feed(
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        # Assert
        assert sorted(parser.labels) == ["B #3", "Root #1"]


class TestBranchesAreClickable:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/tree").get_data(as_text=True)

        # Assert
        for branch_id in (1, 2, 3, 4):
            assert f'data-branch-id="{branch_id}"' in body
            assert f'hx-get="/branches/{branch_id}"' in body
        assert body.count('tabindex="0"') == 4
        assert body.count('hx-target="#panel"') == 4


class TestBranchPanel:
    def test_happy_path(
        self, database: pathlib.Path, snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        # Arrange
        _set(database, 2, goal="Make *A* happen", status=models.Status.DOING)
        client = web.create_app(database).test_client()

        # Act
        response = client.get("/branches/2")

        # Assert
        assert response.status_code == 200
        assert response.get_data(as_text=True) == snapshot

    def test_links(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/2").get_data(as_text=True)

        # Assert
        assert 'value="A"' in body and "#2" in body
        assert 'hx-get="/branches/1"' in body  # parent
        assert 'hx-get="/branches/4"' in body  # child
        assert 'href="#branch-4"' in body

    def test_goal_heading(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/2").get_data(as_text=True)

        # Assert
        assert "<h3>Goal</h3>" in body
        assert 'aria-label="Goal"' in body
        assert "Root goal" not in body

    def test_root_without_goal_text(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/1").get_data(as_text=True)

        # Assert
        assert "></textarea>" in body

    def test_escapes_goal_text(self, database: pathlib.Path) -> None:
        # Arrange
        _set(database, 2, goal="</textarea><script>x</script>")
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/2").get_data(as_text=True)

        # Assert
        assert "&lt;/textarea&gt;&lt;script&gt;" in body
        assert "<script>" not in body

    def test_fields_save_automatically(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/2").get_data(as_text=True)

        # Assert
        assert 'name="title"' in body and 'value="A"' in body
        assert 'name="goal"' in body
        assert 'hx-post="/branches/2/title"' in body
        assert 'hx-post="/branches/2/goal"' in body
        assert body.count('hx-trigger="input changed delay:500ms, blur changed"') == 2
        assert body.count('hx-target="#save-status"') == 2
        assert 'id="save-status"' in body

    def test_live_reload_pauses_while_editing(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/2").get_data(as_text=True)

        # Assert
        assert 'hx-trigger="sse:tree-changed[' in body
        assert "document.activeElement" in body and ".branch-panel" in body

    @pytest.mark.parametrize(
        "path",
        [
            pytest.param("/branches/99", id="missing"),
            pytest.param("/branches/abc", id="not_a_number"),
        ],
    )
    def test_missing(self, database: pathlib.Path, path: str) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act / Assert
        assert client.get(path).status_code == 404

    def test_hidden_below_pruned(self, database: pathlib.Path) -> None:
        # Arrange
        _set(database, 2, pruned_at=sqlalchemy.func.now())
        client = web.create_app(database).test_client()

        # Act / Assert
        assert client.get("/branches/4").status_code == 404


HTMX = {"HX-Request": "true"}


def _title(database: pathlib.Path, branch_id: int) -> str:
    engine = core.open_project(database.parent.parent)
    try:
        return core.get_branch(engine, branch_id).title
    finally:
        engine.dispose()


class TestSaveTitle:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post("/branches/2/title", data={"title": "A2"}, headers=HTMX)

        # Assert
        assert response.status_code == 200
        assert "Saved" in response.get_data(as_text=True)
        assert _title(database, 2) == "A2"

    def test_invalid_title(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post("/branches/2/title", data={"title": ""}, headers=HTMX)

        # Assert
        assert response.status_code == 422
        assert "must not be empty" in response.get_data(as_text=True)
        assert _title(database, 2) == "A"

    def test_missing_branch(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act / Assert
        assert (
            client.post(
                "/branches/99/title", data={"title": "X"}, headers=HTMX
            ).status_code
            == 404
        )

    def test_hidden_below_pruned(self, database: pathlib.Path) -> None:
        # Arrange
        _set(database, 2, pruned_at=sqlalchemy.func.now())
        client = web.create_app(database).test_client()

        # Act / Assert
        assert (
            client.post(
                "/branches/4/title", data={"title": "X"}, headers=HTMX
            ).status_code
            == 404
        )

    def test_missing_field(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act / Assert
        assert (
            client.post("/branches/2/title", data={}, headers=HTMX).status_code == 400
        )

    def test_refuses_requests_not_from_htmx(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post("/branches/2/title", data={"title": "X"})

        # Assert
        assert response.status_code == 403
        assert _title(database, 2) == "A"

    def test_refuses_foreign_origin(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()
        headers = {**HTMX, "Origin": "https://evil.example"}

        # Act
        response = client.post(
            "/branches/2/title", data={"title": "X"}, headers=headers
        )

        # Assert
        assert response.status_code == 403
        assert _title(database, 2) == "A"

    def test_accepts_own_origin(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()
        headers = {**HTMX, "Origin": "http://localhost"}

        # Act / Assert
        assert (
            client.post(
                "/branches/2/title", data={"title": "X"}, headers=headers
            ).status_code
            == 200
        )


class TestHostCheck:
    def test_refuses_foreign_host_names(self, database: pathlib.Path) -> None:
        # Arrange: DNS rebinding — an attacker's domain resolving to this machine
        client = web.create_app(database).test_client()

        # Act
        page = client.get("/", base_url="http://evil.example:8765")
        save = client.post(
            "/branches/2/title",
            data={"title": "X"},
            headers={**HTMX, "Origin": "http://evil.example:8765"},
            base_url="http://evil.example:8765",
        )

        # Assert
        assert page.status_code == 403
        assert save.status_code == 403
        assert _title(database, 2) == "A"

    @pytest.mark.parametrize(
        "base_url",
        [
            pytest.param("http://localhost:8765", id="localhost"),
            pytest.param("http://127.0.0.1:8765", id="ipv4"),
            pytest.param("http://[::1]:8765", id="ipv6"),
            pytest.param("http://192.168.1.20:8765", id="lan_ip"),
        ],
    )
    def test_accepts_local_names_and_ips(
        self, database: pathlib.Path, base_url: str
    ) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act / Assert
        assert client.get("/", base_url=base_url).status_code == 200


class TestSaveGoal:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/2/goal", data={"goal": "line 1\nline 2"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 200
        engine = core.open_project(database.parent.parent)
        assert core.get_branch(engine, 2).goal == "line 1\nline 2"
        engine.dispose()

    def test_allows_empty(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act / Assert
        assert (
            client.post("/branches/2/goal", data={"goal": ""}, headers=HTMX).status_code
            == 200
        )


class TestIndex:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.get("/")

        # Assert
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert "<h1>Root</h1>" in body
        assert saikei.__version__ in body
        assert "<svg" in body

    def test_wires_live_updates(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/").get_data(as_text=True)

        # Assert
        assert 'hx-ext="sse"' in body
        assert 'sse-connect="/events"' in body
        assert 'hx-get="/tree"' in body
        assert 'hx-trigger="sse:tree-changed"' in body

    def test_uses_only_local_scripts(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/").get_data(as_text=True)

        # Assert
        assert 'src="/static/htmx.min.js"' in body
        assert 'src="/static/sse.js"' in body
        without_namespace = body.replace('xmlns="http://www.w3.org/2000/svg"', "")
        assert "http://" not in without_namespace
        assert "https://" not in without_namespace

    def test_serves_static_files(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        responses = [
            client.get(f"/static/{name}") for name in ("htmx.min.js", "sse.js")
        ]

        # Assert
        assert [r.status_code for r in responses] == [200, 200]


class _Stream:
    """Reads an event stream in a background thread. The stream is closed from that same
    thread (closing a generator from another thread while it runs is an error)."""

    def __init__(self, client: flask.testing.FlaskClient) -> None:
        self.chunks: list[str] = []
        self._stop = threading.Event()
        self._response = client.get("/events", buffered=False)
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self) -> None:
        try:
            for chunk in self._response.iter_encoded():
                self.chunks.append(chunk.decode())
                if self._stop.is_set():
                    break
        finally:
            self._response.close()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)


def _wait_for(predicate: collections.abc.Callable[[], bool], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _changes(stream: _Stream) -> int:
    return sum(chunk.count("event: tree-changed") for chunk in stream.chunks)


@pytest.fixture
def fast_events(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(web, "HEARTBEAT_SECONDS", 0.2)


@pytest.mark.usefixtures("fast_events")
class TestEvents:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        stream = _Stream(web.create_app(database).test_client())
        assert _wait_for(lambda: _changes(stream) == 1, 2)

        # Act
        engine = core.open_project(database.parent.parent)
        core.create_branch(engine, 1, "New")
        engine.dispose()

        # Assert
        try:
            assert _wait_for(lambda: _changes(stream) == 2, 2)
        finally:
            stream.stop()

    def test_heartbeat_without_changes(self, database: pathlib.Path) -> None:
        # Arrange
        stream = _Stream(web.create_app(database).test_client())

        # Act
        time.sleep(0.6)
        stream.stop()

        # Assert
        lines = [line for chunk in stream.chunks for line in chunk.splitlines() if line]
        assert any(line == ": heartbeat" for line in lines)
        assert _changes(stream) == 1  # only the one sent on connect

    def test_first_message_is_a_change(self, database: pathlib.Path) -> None:
        # Arrange: a page may have missed changes while it had no connection (server
        # restart, reconnect), so every new connection starts with a refresh
        stream = _Stream(web.create_app(database).test_client())

        # Act
        assert _wait_for(lambda: bool(stream.chunks), 2)
        stream.stop()

        # Assert
        assert stream.chunks[0].startswith("event: tree-changed\n")

    def test_content_type(self, database: pathlib.Path) -> None:
        # Arrange / Act
        response = web.create_app(database).test_client().get("/events", buffered=False)
        response.close()

        # Assert
        assert response.mimetype == "text/event-stream"


class TestPageScript:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        page = client.get("/").get_data(as_text=True)
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert
        assert 'src="/static/page.js"' in page
        assert "htmx:beforeSwap" in script
        assert "htmx:afterSwap" in script
        assert "scrollHeight" in script


class TestRun:
    def test_ignores_flask_debug_environment(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Arrange
        monkeypatch.setenv("FLASK_DEBUG", "1")
        calls: list[dict[str, object]] = []

        def fake_run(self: flask.Flask, **kwargs: object) -> None:
            calls.append(kwargs)

        monkeypatch.setattr(flask.Flask, "run", fake_run)

        # Act
        web.run(database, "127.0.0.1", 8765)

        # Assert
        assert calls == [
            {"host": "127.0.0.1", "port": 8765, "debug": False, "load_dotenv": False}
        ]


class TestPanelWiring:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        page = client.get("/").get_data(as_text=True)
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert
        assert 'id="panel"' in page
        assert page.index('sse-connect="/events"') < page.index('id="panel"')
        for needle in (
            "#branch-",
            "Escape",
            "htmx:responseError",
            "selected",
            "data-close-panel",
        ):
            assert needle in script


class TestHtmxConfig:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        page = client.get("/").get_data(as_text=True)

        # Assert
        assert '<meta name="htmx-config"' in page
        assert "422" in page


class TestEscapeLeavesFieldFirst:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert
        assert ".blur()" in script


class TestFailedSaveFeedback:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert: error answers and network failures of a field's save are shown
        assert "htmx:sendError" in script
        assert "Not saved" in script


class TestCatchUpAfterEditing:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert: a refresh skipped while typing is done once focus leaves the panel
        assert "htmx:sseMessage" in script
        assert "focusout" in script


def _engine_for(database: pathlib.Path) -> sqlalchemy.Engine:
    return core.open_project(database.parent.parent)


class TestCreateChild:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/2/children", data={"title": "New"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert 'data-branch-id="5"' in body
        assert 'value="New"' in body
        assert re.search(r'<textarea class="goal-field"[^>]*data-autofocus', body)
        engine = _engine_for(database)
        parent = core.get_branch(engine, 5).parent
        assert parent is not None and parent.id == 2
        engine.dispose()

    def test_stay_on_parent(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/2/children", data={"title": "New", "stay": "1"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert 'data-branch-id="2"' in body
        assert 'New <span class="id">#5</span>' in body
        assert re.search(r'<input class="new-child-field"[^>]*data-autofocus', body)

    def test_typed_order(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        for title in ("X", "Y", "Z"):
            client.post(
                "/branches/3/children", data={"title": title, "stay": "1"}, headers=HTMX
            )

        # Assert
        engine = _engine_for(database)
        titles = [view.title for view in core.list_branches(engine)]
        engine.dispose()
        assert titles.index("X") < titles.index("Y") < titles.index("Z")

    def test_invalid_title(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post("/branches/2/children", data={"title": ""}, headers=HTMX)

        # Assert
        assert response.status_code == 422
        assert "must not be empty" in response.get_data(as_text=True)
        assert response.headers["HX-Retarget"] == "#save-status"
        assert client.get("/branches/5").status_code == 404

    def test_done_parent(self, database: pathlib.Path) -> None:
        # Arrange
        _set(database, 2, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/2/children", data={"title": "New"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 422
        assert "is done" in response.get_data(as_text=True)
        assert client.get("/branches/5").status_code == 404

    def test_missing_parent(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act / Assert
        assert (
            client.post(
                "/branches/99/children", data={"title": "X"}, headers=HTMX
            ).status_code
            == 404
        )

    def test_hidden_below_pruned(self, database: pathlib.Path) -> None:
        # Arrange
        _set(database, 2, pruned_at=sqlalchemy.func.now())
        client = web.create_app(database).test_client()

        # Act / Assert
        assert (
            client.post(
                "/branches/4/children", data={"title": "X"}, headers=HTMX
            ).status_code
            == 404
        )

    def test_missing_field(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act / Assert
        assert (
            client.post("/branches/2/children", data={}, headers=HTMX).status_code
            == 400
        )

    def test_refuses_requests_not_from_htmx(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act / Assert
        assert (
            client.post("/branches/2/children", data={"title": "X"}).status_code == 403
        )


def _children_entry(body: str) -> str:
    return body.split("<dt>Children</dt>", 1)[1].split("</dd>", 1)[0]


class TestNewChildField:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/2").get_data(as_text=True)
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert: the children list ends in a button that opens the hidden field
        children = _children_entry(body)
        assert (
            '<button type="button" class="add-child">+ Add child</button>' in children
        )
        assert '<div class="new-child" hidden>' in children
        assert 'hx-post="/branches/2/children"' in children
        assert (
            "<kbd>↵</kbd> edit goal · <kbd>⇧</kbd><kbd>↵</kbd> add another" in children
        )
        assert "<form" not in body
        for needle in ("shiftKey", "stay", "data-autofocus", ".add-child"):
            assert needle in script

    def test_open_after_stay(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.post(
            "/branches/2/children", data={"title": "New", "stay": "1"}, headers=HTMX
        ).get_data(as_text=True)

        # Assert
        children = _children_entry(body)
        assert 'class="add-child" hidden' in children
        assert '<div class="new-child">' in children

    def test_no_children(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/3").get_data(as_text=True)

        # Assert
        children = _children_entry(body)
        assert "–" not in children
        assert "+ Add child" in children

    def test_done_branch(self, database: pathlib.Path) -> None:
        # Arrange
        _set(database, 3, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/3").get_data(as_text=True)

        # Assert
        assert "add-child" not in body
        assert "new-child-field" not in body
        assert "–" in _children_entry(body)


class TestAddChildKeepsFocus:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert: pressing "+ Add child" must not take focus (Safari and Firefox move it
        # to the body), or the panel's catch-up reload replaces the just-opened field
        handler = script.split('addEventListener("mousedown"', 1)[1][:300]
        assert ".add-child" in handler
        assert "preventDefault()" in handler


class TestBranchLabels:
    def test_tree(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/tree").get_data(as_text=True)

        # Assert: title, then the id in grey, no brackets
        assert '>A <tspan class="id">#2</tspan></text>' in body

    def test_panel_links(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/2").get_data(as_text=True)

        # Assert: parent and children look like tree branches
        assert (
            '<span class="square n-todo"></span>Root <span class="id">#1</span></a>'
            in body
        )
        assert (
            '<span class="square n-todo"></span>C <span class="id">#4</span></a>'
            in _children_entry(body)
        )

    def test_done(self, database: pathlib.Path) -> None:
        # Arrange
        _set(database, 4, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        # Act
        panel = client.get("/branches/2").get_data(as_text=True)
        own = client.get("/branches/4").get_data(as_text=True)
        tree = client.get("/tree").get_data(as_text=True)

        # Assert
        assert 'class="ref done"' in _children_entry(panel)
        assert '<span class="square n-done"></span>' in _children_entry(panel)
        assert re.search(r'<header class="done">', own)
        assert 'class="t-done">C <tspan class="id">#4</tspan>' in tree

    def test_done_trunk(self, database: pathlib.Path) -> None:
        # Arrange
        for branch in (4, 2, 3, 1):
            _set(database, branch, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        # Act
        tree = client.get("/tree").get_data(as_text=True)

        # Assert: greyed like any done branch, and still drawn as the trunk
        assert 'class="t-root t-done">Root' in tree


class TestPrunePill:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/2").get_data(as_text=True)

        # Assert: a pill in the status row
        status_row = body.split('class="status-buttons"', 1)[1].split("</div>", 1)[0]
        assert 'class="prune"' in status_row
        assert "✂ prune" in status_row


class TestCatchUpKeepsTyping:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert: no catch-up reload while a new sub-goal title is typed or the window is
        # in the background, and a late catch-up never reopens a closed panel
        assert "document.hasFocus()" in script
        assert ".new-child-field" in script.split("focusout", 1)[1]
        assert "X-Catch-Up" in script
        assert "shouldSwap = false" in script


class TestPanelSwapCountsAsCatchUp:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange: replacing the panel removes the focused field, which the browser reports
        # as focus leaving the panel; that must not trigger a catch-up reload (it would
        # replace the fresh panel and lose the focus the server asked for)
        client = web.create_app(database).test_client()

        # Act
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert: some htmx:beforeSwap handler clears the skipped mark for the panel
        handlers = script.split('addEventListener("htmx:beforeSwap"')[1:]
        assert any(
            '"panel"' in body.split("addEventListener", 1)[0]
            and "reloadSkipped = false" in body.split("addEventListener", 1)[0]
            for body in handlers
        )


def _order(database: pathlib.Path) -> list[int]:
    engine = core.open_project(database.parent.parent)
    try:
        return [view.id for view in core.list_branches(engine)]
    finally:
        engine.dispose()


class TestMove:
    """``database`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/3/move", data={"placement": "above", "target": "4"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 200
        assert "Moved" in response.get_data(as_text=True)
        assert _order(database) == [3, 4, 2, 1]

    def test_clamp_message(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/4/move", data={"placement": "below", "target": "2"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 200
        assert "placed directly above parent #2" in response.get_data(as_text=True)

    @pytest.mark.parametrize(
        ("branch", "data", "message"),
        [
            pytest.param(
                3,
                {"placement": "above", "target": "99"},
                "does not exist",
                id="target_missing",
            ),
            pytest.param(
                3,
                {"placement": "sideways", "target": "4"},
                "invalid move",
                id="placement",
            ),
            pytest.param(
                3,
                {"placement": "above", "target": "x"},
                "invalid move",
                id="target_not_int",
            ),
            pytest.param(
                3, {"placement": "above"}, "invalid move", id="target_missing_field"
            ),
            pytest.param(1, {"placement": "above", "target": "4"}, "trunk", id="trunk"),
        ],
    )
    def test_refusals_are_422(
        self, database: pathlib.Path, branch: int, data: dict[str, str], message: str
    ) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(f"/branches/{branch}/move", data=data, headers=HTMX)

        # Assert
        assert response.status_code == 422
        assert message in response.get_data(as_text=True)
        assert _order(database) == [4, 2, 3, 1]

    def test_done_is_422(self, database: pathlib.Path) -> None:
        # Arrange
        _set(database, 3, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/3/move", data={"placement": "above", "target": "4"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 422
        assert "keep their place" in response.get_data(as_text=True)

    def test_pruned_is_404(self, database: pathlib.Path) -> None:
        # Arrange
        _set(database, 3, pruned_at=datetime.datetime(2026, 11, 23))
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/3/move", data={"placement": "above", "target": "4"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 404

    def test_requires_htmx_header(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/3/move", data={"placement": "above", "target": "4"}
        )

        # Assert
        assert response.status_code == 403
        assert _order(database) == [4, 2, 3, 1]


class TestNoPriorityButtons:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/3").get_data(as_text=True)

        # Assert: dragging in the tree reprioritises
        assert "/step" not in body
        assert "move-buttons" not in body

    def test_step_route_gone(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/3/step", data={"direction": "up"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 404


class TestTreeRowData:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        svg = client.get("/tree").get_data(as_text=True)

        # Assert
        assert (
            'data-branch-id="4" data-row="0" data-parent-id="2" data-status="todo"'
            in svg
        )
        assert (
            'data-branch-id="1" data-row="3" data-parent-id="" data-status="todo"'
            in svg
        )


class TestDragScript:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert
        assert "pointerdown" in script
        assert "/move" in script
        assert "placement" in script


class TestDragFeedback:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        page = client.get("/").get_data(as_text=True)
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert: drops report into a status line next to the tree, errors included
        assert 'id="move-status"' in page
        assert 'target: "#move-status"' in script
        assert '"move-status"' in script


def _status(database: pathlib.Path, branch_id: int) -> models.Status:
    engine = core.open_project(database.parent.parent)
    try:
        return core.get_branch(engine, branch_id).status
    finally:
        engine.dispose()


class TestSetStatus:
    """``database`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/4/status", data={"status": "doing"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 200
        assert 'data-branch-id="4"' in response.get_data(as_text=True)
        assert _status(database, 4) is models.Status.DOING

    def test_needs_confirm(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()
        token = core.StatusChange(3, models.Status.DOING, True, (1,), ()).token
        dialog = client.post(
            "/branches/3/status", data={"status": "doing"}, headers=HTMX
        )
        body = dialog.get_data(as_text=True)
        assert dialog.status_code == 409
        assert "#3 moves to top priority; #1 now doing" in body
        assert token in body
        assert _order(database) == [4, 2, 3, 1]

        # Act
        response = client.post(
            "/branches/3/status",
            data={"status": "doing", "confirm": token},
            headers=HTMX,
        )

        # Assert
        assert response.status_code == 200
        assert _order(database)[0] == 3
        assert _status(database, 3) is models.Status.DOING

    @pytest.mark.parametrize(
        ("branch_id", "status", "message"),
        [
            pytest.param(4, "doing", "#1, #2 now doing", id="summary"),
            pytest.param(4, "done", "Saved", id="no_side_effects"),
        ],
    )
    def test_reports_result(
        self, database: pathlib.Path, branch_id: int, status: str, message: str
    ) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            f"/branches/{branch_id}/status", data={"status": status}, headers=HTMX
        )

        # Assert
        shown = re.search(
            r'id="save-status"[^>]*><span class="saved">([^<]*)</span>',
            response.get_data(as_text=True),
        )
        assert shown is not None
        assert shown[1] == message

    def test_stale_token(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/3/status",
            data={"status": "doing", "confirm": "00000000"},
            headers=HTMX,
        )

        # Assert
        assert response.status_code == 409
        assert _order(database) == [4, 2, 3, 1]
        assert _status(database, 3) is models.Status.TODO

    def test_refusal(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/2/status", data={"status": "done"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 422
        assert "has open sub-branches #4" in response.get_data(as_text=True)
        assert response.headers["HX-Retarget"] == "#save-status"

    def test_invalid_status(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/2/status", data={"status": "finished"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 422
        assert "invalid status" in response.get_data(as_text=True)

    def test_requires_htmx(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post("/branches/4/status", data={"status": "doing"})

        # Assert
        assert response.status_code == 403
        assert _status(database, 4) is models.Status.TODO


class TestStatusButtons:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/branches/3").get_data(as_text=True)

        # Assert
        assert body.count('hx-post="/branches/3/status"') == 3
        for status in ("todo", "doing", "done"):
            assert f'"status": "{status}"' in body
        assert body.count('aria-pressed="true"') == 1


class TestPrune:
    """``database`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()
        token = core.Prune(2, (4,)).token
        dialog = client.post("/branches/2/prune", headers=HTMX)
        body = dialog.get_data(as_text=True)
        assert dialog.status_code == 409
        assert "prunes #2 and sub-branches #4" in body
        assert token in body
        assert client.get("/branches/2").status_code == 200

        # Act
        response = client.post(
            "/branches/2/prune", data={"confirm": token}, headers=HTMX
        )

        # Assert
        assert response.status_code == 200
        assert response.get_data(as_text=True) == ""
        assert client.get("/branches/2").status_code == 404
        assert client.get("/branches/4").status_code == 404

    def test_stale_token(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/2/prune", data={"confirm": "00000000"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 409
        assert client.get("/branches/2").status_code == 200

    def test_trunk(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        response = client.post(
            "/branches/1/prune", data={"confirm": "00000000"}, headers=HTMX
        )

        # Assert
        assert response.status_code == 422
        assert "the trunk cannot be pruned" in response.get_data(as_text=True)
        assert response.headers["HX-Retarget"] == "#save-status"

    def test_requires_htmx(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()
        token = core.Prune(3, ()).token

        # Act
        response = client.post("/branches/3/prune", data={"confirm": token})

        # Assert
        assert response.status_code == 403
        assert client.get("/branches/3").status_code == 200


class TestPruneButton:
    @pytest.mark.parametrize(
        ("branch_id", "shown"),
        [
            pytest.param(3, True, id="branch"),
            pytest.param(1, False, id="trunk"),
        ],
    )
    def test_happy_path(
        self, database: pathlib.Path, branch_id: int, shown: bool
    ) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get(f"/branches/{branch_id}").get_data(as_text=True)

        # Assert
        assert (f'hx-post="/branches/{branch_id}/prune"' in body) is shown

    def test_empty_panel_closes(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        script = client.get("/static/page.js").get_data(as_text=True)

        # Assert
        assert "if (!id) closePanel();" in script
