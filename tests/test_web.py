import collections.abc
import html
import html.parser
import pathlib
import threading
import time

import flask
import flask.testing
import pytest
import sqlalchemy
import sqlalchemy.orm
import syrupy.assertion

import aiprojman
from aiprojman import core, models, web


def _set(database: pathlib.Path, goal_id: int, **values: object) -> None:
    engine = core.open_project(database.parent.parent)
    with sqlalchemy.orm.Session(engine) as session:
        session.execute(
            sqlalchemy.update(models.Goal)
            .where(models.Goal.id == goal_id)
            .values(**values)
        )
        session.commit()
    engine.dispose()


def _project(folder: pathlib.Path, *branches: tuple[int, str]) -> pathlib.Path:
    """Project with root "Root" (id 1) and the given (parent_id, title) branches (ids 2, 3, ...)."""
    database = core.init_project(folder, "Root")
    engine = core.open_project(folder)
    for parent_id, title in branches:
        core.create_goal(engine, parent_id, title)
    engine.dispose()
    return database


@pytest.fixture
def database(tmp_path: pathlib.Path) -> pathlib.Path:
    return _project(tmp_path, (1, "A"), (1, "B"), (2, "C"))


class _Texts(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.labels: list[str] = []
        self._in_text = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._in_text = tag == "text"

    def handle_endtag(self, tag: str) -> None:
        self._in_text = False

    def handle_data(self, data: str) -> None:
        if self._in_text and data.strip():
            self.labels.append(data.strip())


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
        for goal_id, rank in {2: -3, 3: -2, 4: -6, 5: -4, 6: -5}.items():
            _set(database, goal_id, rank=rank)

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
        assert sorted(parser.labels) == ["A (#2)", "B (#3)", "C (#4)", "Root (#1)"]

    def test_escapes_titles(self, tmp_path: pathlib.Path) -> None:
        # Arrange
        database = _project(tmp_path, (1, 'a<b & "c"'))

        # Act
        body = (
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        # Assert
        assert "a&lt;b &amp; &#34;c&#34; (#2)" in body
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
        assert sorted(parser.labels) == ["B (#3)", "Root (#1)"]


class TestGoalsAreClickable:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/tree").get_data(as_text=True)

        # Assert
        for goal_id in (1, 2, 3, 4):
            assert f'data-goal-id="{goal_id}"' in body
            assert f'hx-get="/goals/{goal_id}"' in body
        assert body.count('tabindex="0"') == 4
        assert body.count('hx-target="#panel"') == 4


class TestRenderGoalText:
    def test_happy_path(self) -> None:
        # Arrange / Act
        rendered = web.render_goal_text("*hi*")

        # Assert
        assert "<em>hi</em>" in rendered

    @pytest.mark.parametrize(
        "text",
        [
            pytest.param("<script>alert(1)</script>", id="script"),
            pytest.param('<img src=x onerror="alert(1)">', id="img_onerror"),
        ],
    )
    def test_escapes_raw_html(self, text: str) -> None:
        # Arrange / Act
        rendered = web.render_goal_text(text)

        # Assert
        assert "<script" not in rendered
        assert "<img" not in rendered
        assert "&lt;" in rendered

    def test_keeps_links(self) -> None:
        # Arrange / Act
        rendered = web.render_goal_text("[x](https://e.org)")

        # Assert
        assert '<a href="https://e.org">x</a>' in rendered

    @pytest.mark.parametrize(
        "text",
        [
            pytest.param("[x](javascript:alert(1))", id="inline"),
            pytest.param("[x](JavaScript:alert(1))", id="mixed_case"),
            pytest.param("[r]\n\n[r]: javascript:alert(1)", id="reference"),
            pytest.param("[x](javascript&#58;alert(1))", id="entity_encoded"),
            pytest.param("![i](javascript:alert(1))", id="image"),
        ],
    )
    def test_drops_unsafe_link_schemes(self, text: str) -> None:
        # Arrange / Act
        rendered = web.render_goal_text(text)

        # Assert
        assert "javascript" not in html.unescape(rendered).lower()

    @pytest.mark.parametrize(
        ("text", "href"),
        [
            pytest.param("[x](https://e.org)", "https://e.org", id="https"),
            pytest.param("[x](mailto:a@e.org)", "mailto:a@e.org", id="mailto"),
            pytest.param("[x](#goal-3)", "#goal-3", id="fragment"),
            pytest.param("<https://e.org>", "https://e.org", id="autolink"),
        ],
    )
    def test_keeps_safe_links(self, text: str, href: str) -> None:
        # Arrange / Act
        rendered = web.render_goal_text(text)

        # Assert
        assert f'href="{href}"' in rendered

    def test_renders_code_spans_as_typed(self) -> None:
        # Arrange / Act
        rendered = web.render_goal_text("`a<b && c -> d`")

        # Assert
        assert "<code>a&lt;b &amp;&amp; c -&gt; d</code>" in rendered

    def test_renders_blockquotes(self) -> None:
        # Arrange / Act
        rendered = web.render_goal_text("> quote")

        # Assert
        assert "<blockquote>" in rendered

    def test_empty(self) -> None:
        # Arrange / Act / Assert
        assert web.render_goal_text("  ") == "(none)"


class TestGoalPanel:
    def test_happy_path(
        self, database: pathlib.Path, snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        # Arrange
        _set(database, 2, goal="Make *A* happen", status=models.Status.DOING)
        client = web.create_app(database).test_client()

        # Act
        response = client.get("/goals/2")

        # Assert
        assert response.status_code == 200
        assert response.get_data(as_text=True) == snapshot

    def test_links(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/goals/2").get_data(as_text=True)

        # Assert
        assert "A (#2)" in body
        assert 'hx-get="/goals/1"' in body  # parent
        assert 'hx-get="/goals/4"' in body  # child
        assert 'href="#goal-4"' in body

    def test_root_without_goal_text(self, database: pathlib.Path) -> None:
        # Arrange
        client = web.create_app(database).test_client()

        # Act
        body = client.get("/goals/1").get_data(as_text=True)

        # Assert
        assert "(none)" in body

    @pytest.mark.parametrize(
        "path",
        [
            pytest.param("/goals/99", id="missing"),
            pytest.param("/goals/abc", id="not_a_number"),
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
        assert client.get("/goals/4").status_code == 404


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
        assert aiprojman.__version__ in body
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
        core.create_goal(engine, 1, "New")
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
            "#goal-",
            "Escape",
            "htmx:responseError",
            "selected",
            "data-close-panel",
        ):
            assert needle in script
