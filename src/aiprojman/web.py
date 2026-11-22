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

    Blocks until the process is interrupted. Debug mode and ``.env`` loading are forced off,
    so an exported ``FLASK_DEBUG`` cannot expose the Werkzeug debugger on a UI without auth.
    """
    create_app().run(host=host, port=port, debug=False, load_dotenv=False)
