import flask
import pytest

import aiprojman
from aiprojman import web


class TestCreateApp:
    def test_happy_path(self) -> None:
        # Arrange
        client = web.create_app().test_client()

        # Act
        response = client.get("/")

        # Assert
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert "aiprojman" in body
        assert aiprojman.__version__ in body


class TestRun:
    def test_ignores_flask_debug_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Arrange
        monkeypatch.setenv("FLASK_DEBUG", "1")
        calls: list[dict[str, object]] = []

        def fake_run(self: flask.Flask, **kwargs: object) -> None:
            calls.append(kwargs)

        monkeypatch.setattr(flask.Flask, "run", fake_run)

        # Act
        web.run("127.0.0.1", 8765)

        # Assert
        assert calls == [
            {"host": "127.0.0.1", "port": 8765, "debug": False, "load_dotenv": False}
        ]
