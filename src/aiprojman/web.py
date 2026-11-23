"""Web UI entrypoint, used by the human."""

import pathlib

import flask

from aiprojman import core, db, layout


def create_app(database: pathlib.Path) -> flask.Flask:
    """Build the web UI for the project whose database is at ``database``."""
    app = flask.Flask(__name__)
    engine = db.open_database(database)

    def render_context() -> dict[str, object]:
        nodes = core.tree_nodes(engine)
        root_title = next((n.title for n in nodes if n.parent_id is None), "aiprojman")
        return {
            "tree": layout.layout_tree(nodes),
            "root_title": root_title,
            "version": core.version(),
            "root_size": layout.ROOT_NODE,
            "node_size": layout.NODE,
        }

    @app.get("/")
    def index() -> str:
        return flask.render_template("index.html", **render_context())

    @app.get("/tree")
    def tree() -> flask.Response:
        svg = flask.render_template("tree.svg", **render_context())
        return flask.Response(svg, mimetype="image/svg+xml")

    return app


def run(database: pathlib.Path, host: str, port: int) -> None:
    """Serve the web UI with Flask's development server.

    Blocks until the process is interrupted. Debug mode and ``.env`` loading are forced off,
    so an exported ``FLASK_DEBUG`` cannot expose the Werkzeug debugger on a UI without auth.
    """
    create_app(database).run(host=host, port=port, debug=False, load_dotenv=False)
