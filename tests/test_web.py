import html.parser
import pathlib

import flask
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
