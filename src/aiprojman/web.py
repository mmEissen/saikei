"""Web UI entrypoint, used by the human."""

import collections.abc
import html
import pathlib
import sqlite3
import time
import urllib.parse
import xml.etree.ElementTree

import flask
import markdown
import markdown.treeprocessors
import markupsafe

from aiprojman import core, db, layout

POLL_SECONDS = 0.5
"""How often /events checks the database for changes."""
HEARTBEAT_SECONDS = 15.0
"""How often /events sends a comment line when nothing changed, to keep the stream alive."""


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

    @app.get("/goals/<int:goal_id>")
    def goal(goal_id: int) -> str:
        if goal_id not in {node.id for node in core.tree_nodes(engine)}:
            flask.abort(404)
        details = core.get_goal(engine, goal_id)
        return flask.render_template(
            "goal.html", goal=details, goal_text=render_goal_text(details.goal)
        )

    @app.get("/events")
    def events() -> flask.Response:
        return flask.Response(
            _change_events(database),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    return app


_SAFE_URL_SCHEMES = frozenset({"", "http", "https", "mailto"})


def _is_safe_url(url: str) -> bool:
    # Browsers decode entities and ignore whitespace and control characters inside a scheme
    # ("java\tscript:"), so normalise the same way before reading the scheme.
    cleaned = "".join(ch for ch in html.unescape(url) if ch > " " and ch != "\x7f")
    return urllib.parse.urlsplit(cleaned).scheme.lower() in _SAFE_URL_SCHEMES


class _DropUnsafeUrls(markdown.treeprocessors.Treeprocessor):
    """Removes link and image targets with any scheme but http, https or mailto."""

    def run(self, root: xml.etree.ElementTree.Element) -> None:
        for element in root.iter():
            for attribute in ("href", "src"):
                value = element.get(attribute)
                if value is not None and not _is_safe_url(value):
                    del element.attrib[attribute]


def render_goal_text(text: str) -> markupsafe.Markup:
    """Render a goal's text from markdown for the panel.

    The agent writes goal text, and it must never run as markup in the page: raw HTML is
    not interpreted (it shows as text), and link/image targets other than http, https,
    mailto, relative or ``#...`` are dropped. Markdown syntax works as usual.
    """
    if not text.strip():
        return markupsafe.Markup("(none)")
    renderer = markdown.Markdown()
    renderer.preprocessors.deregister("html_block")
    renderer.inlinePatterns.deregister("html")
    # After inline processing and unescaping, so the final URLs are checked.
    renderer.treeprocessors.register(_DropUnsafeUrls(renderer), "drop_unsafe_urls", -1)
    return markupsafe.Markup(renderer.convert(text))


def _change_events(database: pathlib.Path) -> collections.abc.Iterator[str]:
    """Server-sent events: ``tree-changed`` whenever any connection commits to the database.

    SQLite's ``data_version`` changes when another connection commits. The first message
    is a ``tree-changed`` sent once the starting version is known, so nothing committed
    before or after the connection can be missed.
    """
    # Used by one thread at a time, but the thread may change between messages (the server
    # can resume a stream elsewhere), so the default same-thread check is off.
    connection = sqlite3.connect(database, timeout=5, check_same_thread=False)
    try:

        def data_version() -> int:
            row: tuple[int] = connection.execute("PRAGMA data_version").fetchone()
            return row[0]

        version = data_version()
        # A page may have missed changes while it had no connection (first load racing a
        # commit, server restart, reconnect): every connection starts with a refresh.
        yield "event: tree-changed\ndata: \n\n"
        last_sent = time.monotonic()
        while True:
            time.sleep(POLL_SECONDS)
            current = data_version()
            if current != version:
                version = current
                last_sent = time.monotonic()
                yield "event: tree-changed\ndata: \n\n"
            elif time.monotonic() - last_sent >= HEARTBEAT_SECONDS:
                last_sent = time.monotonic()
                yield ": heartbeat\n\n"
    finally:
        connection.close()


def run(database: pathlib.Path, host: str, port: int) -> None:
    """Serve the web UI with Flask's development server.

    Blocks until the process is interrupted. Debug mode and ``.env`` loading are forced off,
    so an exported ``FLASK_DEBUG`` cannot expose the Werkzeug debugger on a UI without auth.
    """
    create_app(database).run(host=host, port=port, debug=False, load_dotenv=False)
