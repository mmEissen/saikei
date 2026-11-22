"""Web UI entrypoint, used by the human."""

import flask

from aiprojman import core


def create_app() -> flask.Flask:
    """Build the web UI application."""
    app = flask.Flask(__name__)

    @app.get("/")
    def index() -> str:
        return flask.render_template("index.html", version=core.version())

    return app


def run(host: str, port: int) -> None:
    """Serve the web UI with Flask's development server.

    Blocks until the process is interrupted.
    """
    create_app().run(host=host, port=port)
