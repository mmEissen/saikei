"""Web UI entrypoint, used by the human."""

import collections.abc
import dataclasses
import errno
import hashlib
import ipaddress
import os
import pathlib
import re
import shutil
import socket
import sqlite3
import subprocess
import time
import urllib.parse
import uuid

import flask
import markupsafe
import sqlalchemy
import werkzeug.serving
import werkzeug.utils
from werkzeug import _reloader

from saikei import core, db, history, layout, markdown, models, proposals

POLL_SECONDS = 0.5
"""How often /events checks the database for changes."""
HEARTBEAT_SECONDS = 15.0
"""How often /events sends a comment line when nothing changed, to keep the stream alive."""
SESSION_START_SECONDS = 60
"""How long the headless first turn of a new Claude Code session may take."""


def create_app(database: pathlib.Path) -> flask.Flask:
    """Build the web UI for the project whose database is at ``database``."""
    app = flask.Flask(__name__)
    app.add_template_filter(markdown.render, "markdown")
    app.add_template_filter(markdown.file_link, "file_link")
    app.add_template_filter(core.local_time, "local_time")
    app.add_template_global(core.format_worked, "format_worked")
    app.add_template_global(core.format_tokens, "format_tokens")
    app.add_template_global(core.format_cost, "format_cost")
    app.add_template_global(_summary_parts, "summary_parts")
    app.context_processor(
        lambda: {"sizes": list(models.Size), "change_line": _change_line}
    )
    engine = db.open_database(database, actor=models.Actor.USER)
    app.add_template_global(lambda: bool(proposals.pending(engine)), "proposal_waiting")

    def proposal_state() -> tuple[
        dict[str, object], list[layout.Node] | None, list[layout.Node]
    ]:
        """The proposal panel's template values, the preview (if any) and the tree."""
        pending = proposals.pending(engine)
        preview = proposals.preview(engine, pending[0]) if pending else None
        current = core.tree_nodes(engine)
        refs = {node.id: node for node in preview or ()}
        refs.update(
            (node.id, dataclasses.replace(node, mark=refs[node.id].mark))
            if node.id in refs
            else (node.id, node)
            for node in current
        )
        return {"proposals": pending, "refs": refs}, preview, current

    def render_context() -> dict[str, object]:
        panel, preview, current = proposal_state()
        nodes = current if preview is None else preview
        root_title = next((n.title for n in nodes if n.parent_id is None), "saikei")
        return {
            **panel,
            "tree": layout.layout_tree(nodes),
            "preview": preview is not None,
            "root_title": root_title,
            "version": core.version(),
        }

    @app.get("/")
    def index() -> str:
        return flask.render_template("index.html", **render_context())

    @app.get("/tree")
    def tree() -> str:
        return flask.render_template("tree.html", **render_context())

    def proposal_panel(message: str | None = None) -> str:
        return flask.render_template(
            "proposals.html", **proposal_state()[0], message=message
        )

    @app.get("/proposals")
    def proposal_list() -> str:
        return proposal_panel()

    @app.post("/proposals/<int:proposal_id>/accept")
    def accept_proposal(proposal_id: int) -> tuple[str, int]:
        try:
            status = proposals.accept(engine, proposal_id)
        except proposals.NotPendingError as error:
            return proposal_panel(str(error)), 409
        if status is models.ProposalStatus.STALE:
            return proposal_panel(
                "Not applied: the tree changed since it was proposed"
            ), 409
        return proposal_panel(), 200

    @app.post("/proposals/<int:proposal_id>/reject")
    def reject_proposal(proposal_id: int) -> tuple[str, int]:
        try:
            proposals.reject(
                engine, proposal_id, flask.request.form.get("reason", "").strip()
            )
        except proposals.NotPendingError as error:
            return proposal_panel(str(error)), 409
        return proposal_panel(), 200

    @app.get("/compost")
    def compost() -> str:
        trees = [
            layout.layout_tree(core.compost_layout_nodes(entry))
            for entry in core.compost(engine)
        ]
        return flask.render_template("compost.html", trees=trees)

    @app.post("/compost/<int:branch_id>/restore")
    def restore(branch_id: int) -> tuple[str, int]:
        try:
            parent_id = int(flask.request.form.get("parent", ""))
        except ValueError:
            return flask.render_template(
                "save_status.html", error="invalid parent"
            ), 422
        try:
            core.restore_branch(engine, branch_id, parent_id)
        except (
            core.BranchNotFoundError,
            core.NotInCompostError,
            core.BranchPrunedError,
            core.BranchDoneError,
        ) as error:
            return flask.render_template("save_status.html", error=str(error)), 422
        return flask.render_template("save_status.html", message="Restored"), 200

    def branch_panel(branch_id: int, **values: object) -> str:
        """The branch's panel; while a proposal waits, the branch as it leaves it."""
        pending = proposals.pending(engine)
        proposed = (
            proposals.preview_branch(engine, pending[0], branch_id) if pending else None
        )
        shown = {node.id for node in core.tree_nodes(engine)}
        if proposed is None:
            if branch_id not in shown:
                flask.abort(404)
            return flask.render_template(
                "branch.html", branch=core.get_branch(engine, branch_id), **values
            )
        return flask.render_template(
            "branch.html",
            branch=proposed,
            proposed=True,
            new=branch_id not in shown,
            **values,
        )

    @app.get("/branches/<int:branch_id>")
    def branch(branch_id: int) -> str:
        return branch_panel(branch_id)

    @app.post("/branches/<int:branch_id>/title")
    def save_title(branch_id: int) -> tuple[str, int]:
        title = require_shown_branch_and_field(branch_id, "title")
        try:
            core.edit_title(engine, branch_id, title)
        except core.InvalidTitleError as error:
            return flask.render_template("save_status.html", error=str(error)), 422
        return flask.render_template("save_status.html", error=None), 200

    @app.post("/branches/<int:branch_id>/goal")
    def save_goal(branch_id: int) -> tuple[str, int]:
        core.edit_goal(
            engine, branch_id, require_shown_branch_and_field(branch_id, "goal")
        )
        return flask.render_template("save_status.html", error=None), 200

    @app.get("/branches/<int:branch_id>/details")
    def rendered_details(branch_id: int) -> markupsafe.Markup:
        require_shown_branch(branch_id)
        return markdown.render(core.get_branch(engine, branch_id).details)

    @app.post("/branches/<int:branch_id>/details")
    def save_details(branch_id: int) -> tuple[str, int]:
        core.edit_details(
            engine, branch_id, require_shown_branch_and_field(branch_id, "details")
        )
        return flask.render_template("save_status.html", error=None), 200

    @app.post("/branches/<int:branch_id>/threads")
    def start_thread(branch_id: int) -> str | flask.Response:
        text = require_shown_branch_and_field(branch_id, "text")
        try:
            core.start_thread(engine, branch_id, text)
        except core.EmptyCommentError as error:
            return status_line_error(str(error))
        return branch_panel(branch_id)

    @app.post("/threads/<int:thread_id>/comments")
    def reply(thread_id: int) -> str | flask.Response:
        branch_id = core.thread_branch(engine, thread_id)
        if branch_id is None:
            flask.abort(404)
        text = require_shown_branch_and_field(branch_id, "text")
        try:
            core.reply(engine, thread_id, text)
        except core.EmptyCommentError as error:
            return status_line_error(str(error))
        return branch_panel(branch_id)

    project_root = database.resolve().parent.parent

    @app.post("/branches/<int:branch_id>/documents/<document>/approve")
    def approve_document(branch_id: int, document: str) -> str | flask.Response:
        kind = shown_document(branch_id, document)
        build = flask.request.form.get("build")
        if build is not None and build not in set(models.BuildMode):
            flask.abort(400)
        try:
            core.approve_document(
                engine,
                branch_id,
                kind,
                models.BuildMode(build) if build else None,
                path=flask.request.form.get("path"),
            )
        except (
            core.DocumentNotWaitingError,
            core.DocumentChangedError,
            core.BuildModeError,
        ) as error:
            return status_line_error(str(error))
        return branch_panel(branch_id)

    def shown_document(branch_id: int, document: str) -> models.Document:
        """The ``models.Document`` named in the URL; 404 unless it and the branch exist."""
        require_shown_branch(branch_id)
        try:
            return models.Document(document)
        except ValueError:
            flask.abort(404)

    media_root = project_root / db.MEDIA_PATH

    @app.get("/media/<path:name>")
    def media(name: str) -> flask.Response:
        """An image under ``.bonsai/media/``, for images in markdown."""
        file = (media_root / name).resolve()
        if (
            not file.is_relative_to(media_root.resolve())
            or not file.is_file()
            or file.suffix.lower() not in _IMAGE_SUFFIXES
        ):
            flask.abort(404)
        response = flask.send_file(file)
        response.headers["Content-Security-Policy"] = "sandbox"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.post("/media")
    def upload_media() -> flask.Response | tuple[flask.Response, int]:
        """Save an uploaded image under ``.bonsai/media/``; answer its repo path."""
        flask.request.max_content_length = _MAX_IMAGE_BYTES + 64 * 1024
        upload = flask.request.files.get("file")
        if upload is None:
            flask.abort(400)
        name = pathlib.PurePath(upload.filename or "")
        suffix = name.suffix.lower()
        if suffix not in _IMAGE_SUFFIXES:
            kinds = ", ".join(s.removeprefix(".") for s in _IMAGE_SUFFIXES_SHOWN)
            return flask.jsonify(error=f"Not an image: {kinds}"), 422
        data = upload.read(_MAX_IMAGE_BYTES + 1)
        if len(data) > _MAX_IMAGE_BYTES:
            return flask.jsonify(error="Image larger than 10 MB"), 422
        stem = werkzeug.utils.secure_filename(name.stem) or "image"
        digest = hashlib.sha256(data).hexdigest()[:8]
        file = media_root / f"{stem}-{digest}{suffix}"
        media_root.mkdir(parents=True, exist_ok=True)
        if not file.exists():
            file.write_bytes(data)
        return flask.jsonify(path=file.relative_to(project_root).as_posix())

    @app.post("/open")
    def open_in_editor() -> tuple[str, int]:
        """Open a project file (a repo link in details) in VS Code."""
        file = (project_root / flask.request.form.get("path", "")).resolve()
        if not file.is_relative_to(project_root) or not file.is_file():
            error = f"File not found: {flask.request.form.get('path', '')}"
            return flask.render_template("save_status.html", error=error), 422
        code = shutil.which("code")
        if code is None:
            error = "VS Code `code` command not found"
            return flask.render_template("save_status.html", error=error), 422
        result = subprocess.run(
            [code, str(file)], capture_output=True, text=True, timeout=10, check=False
        )
        if result.returncode != 0:
            error = result.stderr.strip() or f"`code` failed ({result.returncode})"
            return flask.render_template("save_status.html", error=error), 422
        return "", 204

    @app.post("/branches/<int:branch_id>/session")
    def open_session(branch_id: int) -> flask.Response:
        """Open the branch's Claude Code session in VS Code (``code --open-url``: a page
        in VS Code's own browser cannot open ``vscode://`` links); start one if it has none.

        A new session gets its first turn headless (no tools), is linked to the branch,
        and opens with "go" in its input box. It is started as a VS Code session
        (``CLAUDE_CODE_ENTRYPOINT``): the extension refuses to open other sessions.
        """
        require_shown_branch(branch_id)
        code = shutil.which("code")
        if code is None:
            return status_line_error("VS Code `code` command not found")
        linked = core.get_branch(engine, branch_id).session_id
        if linked is None:
            claude = shutil.which("claude")
            if claude is None:
                return status_line_error("Claude Code `claude` command not found")
            new = str(uuid.uuid4())
            prompt = (
                f"You work on branch #{branch_id}. Use no tools now. When the user "
                f"writes next, start with /bonsai:start-branch {branch_id}. "
                f"Reply only: Ready for #{branch_id}."
            )
            try:
                result = subprocess.run(
                    [claude, "-p", "--session-id", new, prompt],
                    cwd=project_root,
                    env={**os.environ, "CLAUDE_CODE_ENTRYPOINT": "claude-vscode"},
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=SESSION_START_SECONDS,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return status_line_error(
                    f"`claude` did not answer in {SESSION_START_SECONDS} s"
                )
            if result.returncode != 0:
                return status_line_error(
                    result.stderr.strip() or f"`claude` failed ({result.returncode})"
                )
            try:
                linked = core.link_session(engine, branch_id, new)
            except (core.BranchNotFoundError, core.BranchPrunedError) as error:
                return status_line_error(str(error))
            first_open = linked == new
        else:
            first_open = False
        url = f"vscode://anthropic.claude-code/open?session={linked}"
        opened = subprocess.run(
            [code, "--open-url", f"{url}&prompt=go" if first_open else url],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if opened.returncode != 0:
            return status_line_error(
                opened.stderr.strip() or f"`code` failed ({opened.returncode})"
            )
        return flask.make_response("", 204)

    @app.post("/branches/<int:branch_id>/children")
    def create_child(branch_id: int) -> flask.Response:
        title = require_shown_branch_and_field(branch_id, "title")
        stay = flask.request.form.get("stay") == "1"
        try:
            child_id = core.create_branch(engine, branch_id, title)
        except (core.InvalidTitleError, core.BranchDoneError) as error:
            # Keep the panel (and the typed title).
            return status_line_error(str(error))
        # Enter: continue on the new branch (its goal text); Shift+Enter: stay here and
        # add the next sub-branch.
        shown, focus = (branch_id, "new-child") if stay else (child_id, "goal-text")
        return flask.make_response(
            flask.render_template(
                "branch.html", branch=core.get_branch(engine, shown), focus=focus
            )
        )

    @app.post("/branches/<int:branch_id>/move")
    def move(branch_id: int) -> tuple[str, int]:
        placement = require_shown_branch_and_field(branch_id, "placement")
        try:
            parsed = core.Placement(placement)
            target_id = int(flask.request.form.get("target", ""))
            branch_ids = shown_selection(branch_id)
        except ValueError:
            return flask.render_template("save_status.html", error="invalid move"), 422
        with_children = flask.request.form.get("with_children") == "1"
        return moved(
            lambda: core.move_branches(
                engine, branch_ids, parsed, target_id, with_descendants=with_children
            )
        )

    @app.post("/branches/<int:branch_id>/parent")
    def reparent(branch_id: int) -> tuple[str, int]:
        require_shown_branch(branch_id)
        try:
            parent_id = int(flask.request.form.get("parent", ""))
            branch_ids = shown_selection(branch_id)
        except ValueError:
            return flask.render_template(
                "save_status.html", error="invalid parent"
            ), 422
        confirmed = flask.request.form.get("confirm")
        with_children = flask.request.form.get("with_children") == "1"
        try:
            result = core.reparent_branches(
                engine,
                branch_ids,
                parent_id,
                confirmed=confirmed,
                with_descendants=with_children,
            )
        except core.ReparentConfirmationNeededError as error:
            return (
                flask.render_template(
                    "move_confirm.html",
                    reparent=error.reparent,
                    branch_id=branch_id,
                    values={
                        "parent": parent_id,
                        "confirm": error.reparent.token,
                        **({"with_children": "1"} if with_children else {}),
                        **(
                            {"selected": [str(i) for i in branch_ids[1:]]}
                            if branch_ids[1:]
                            else {}
                        ),
                    },
                ),
                409,
            )
        except (
            core.BranchNotFoundError,
            core.BranchPrunedError,
            core.BranchDoneError,
            core.TrunkMoveError,
            core.ReparentCycleError,
        ) as error:
            return flask.render_template("save_status.html", error=str(error)), 422
        return flask.render_template("save_status.html", message=result.summary), 200

    @app.post("/branches/<int:branch_id>/status")
    def set_status(branch_id: int) -> flask.Response:
        value = require_shown_branch_and_field(branch_id, "status")
        try:
            status = models.Status(value)
        except ValueError:
            return status_line_error("invalid status")
        confirmed = flask.request.form.get("confirm")
        try:
            change = core.set_status(engine, branch_id, status, confirmed=confirmed)
        except core.ConfirmationNeededError as error:
            return flask.make_response(
                flask.render_template(
                    "branch.html",
                    branch=core.get_branch(engine, branch_id),
                    change=error.change,
                ),
                409,
            )
        except (
            core.BranchNotFoundError,
            core.BranchPrunedError,
            core.BranchDoneError,
            core.OpenChildrenError,
        ) as error:
            return status_line_error(str(error))
        return flask.make_response(
            flask.render_template(
                "branch.html",
                branch=core.get_branch(engine, branch_id),
                message=change.summary or "Saved",
            )
        )

    @app.post("/branches/<int:branch_id>/prune")
    def prune(branch_id: int) -> flask.Response:
        require_shown_branch(branch_id)
        confirmed = flask.request.form.get("confirm")
        try:
            core.prune_branch(engine, branch_id, confirmed=confirmed)
        except core.PruneConfirmationNeededError as error:
            return flask.make_response(
                flask.render_template(
                    "branch.html",
                    branch=core.get_branch(engine, branch_id),
                    prune=error.prune,
                ),
                409,
            )
        except (
            core.BranchNotFoundError,
            core.BranchPrunedError,
            core.TrunkPruneError,
            core.DonePruneError,
        ) as error:
            return status_line_error(str(error))
        # An empty panel closes it.
        return flask.make_response("")

    @app.post("/undo")
    def undo() -> tuple[str, int]:
        return stepped(core.undo, "Nothing to undo")

    @app.post("/redo")
    def redo() -> tuple[str, int]:
        return stepped(core.redo, "Nothing to redo")

    def stepped(
        step: collections.abc.Callable[[sqlalchemy.Engine], history.Step],
        nothing: str,
    ) -> tuple[str, int]:
        try:
            summary = step(engine).summary
        except history.NothingToUndoError, history.NothingToRedoError:
            return flask.render_template("save_status.html", message=nothing), 200
        except history.StepRefusedError as error:
            return flask.render_template("save_status.html", error=str(error)), 422
        message = summary[0].upper() + summary[1:]
        return flask.render_template("save_status.html", message=message), 200

    @app.post("/branches/<int:branch_id>/estimate")
    def set_estimate(branch_id: int) -> flask.Response:
        value = require_shown_branch_and_field(branch_id, "estimate")
        try:
            estimate = models.Size(value) if value else None
        except ValueError:
            return status_line_error("invalid estimate")
        try:
            core.edit_estimate(engine, branch_id, estimate)
        except (core.BranchNotFoundError, core.BranchPrunedError) as error:
            return status_line_error(str(error))
        return flask.make_response(
            flask.render_template(
                "branch.html",
                branch=core.get_branch(engine, branch_id),
                message="Saved",
            )
        )

    @app.post("/branches/<int:branch_id>/owned")
    def set_owned(branch_id: int) -> flask.Response:
        value = require_shown_branch_and_field(branch_id, "owned")
        if value not in ("true", "false"):
            return status_line_error("invalid owned")
        try:
            core.set_owned(engine, branch_id, value == "true")
        except (core.BranchNotFoundError, core.BranchPrunedError) as error:
            return status_line_error(str(error))
        return flask.make_response(
            flask.render_template(
                "branch.html",
                branch=core.get_branch(engine, branch_id),
                message="Saved",
            )
        )

    def status_line_error(message: str) -> flask.Response:
        """A 422 shown in the panel's status line, leaving the rest of the panel as is."""
        response = flask.make_response(
            flask.render_template("save_status.html", error=message), 422
        )
        response.headers["HX-Retarget"] = "#save-status"
        response.headers["HX-Reswap"] = "innerHTML"
        return response

    def moved(
        move: collections.abc.Callable[[], core.MoveResult],
    ) -> tuple[str, int]:
        try:
            result = move()
        except (
            core.BranchNotFoundError,
            core.BranchPrunedError,
            core.BranchDoneError,
            core.TrunkMoveError,
            core.SameBranchMoveError,
        ) as error:
            return flask.render_template("save_status.html", error=str(error)), 422
        message = result.message or "Moved"
        return flask.render_template("save_status.html", message=message), 200

    def require_shown_branch(branch_id: int) -> None:
        if branch_id not in {node.id for node in core.tree_nodes(engine)}:
            flask.abort(404)

    def shown_selection(branch_id: int) -> list[int]:
        """``branch_id`` and the form's ``selected`` ids; 404 unless all are shown.

        Raises ValueError when a ``selected`` value is not an integer.
        """
        selected = [int(value) for value in flask.request.form.getlist("selected")]
        shown = {node.id for node in core.tree_nodes(engine)}
        if not shown.issuperset(selected):
            flask.abort(404)
        return [branch_id, *selected]

    def require_shown_branch_and_field(branch_id: int, field: str) -> str:
        require_shown_branch(branch_id)
        value = flask.request.form.get(field)
        if value is None:
            flask.abort(400)
        return value

    @app.before_request
    def guard() -> None:
        _guard_request(flask.request)

    @app.get("/events")
    def events() -> flask.Response:
        return flask.Response(
            _change_events(database),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    return app


def _summary_parts(text: str, refs: dict[int, layout.Node]) -> list[str | layout.Node]:
    """``text`` split into plain text and the branches its ``#id`` references name."""
    parts: list[str | layout.Node] = []
    for index, piece in enumerate(_REFERENCE.split(text)):
        if index % 2 == 0:
            if piece:
                parts.append(piece)
        elif int(piece) in refs:
            parts.append(refs[int(piece)])
        else:
            parts.append(f"#{piece}")
    return parts


_REFERENCE = re.compile(r"#(\d+)")
_IMAGE_SUFFIXES_SHOWN = (".png", ".jpg", ".gif", ".webp", ".avif", ".svg")
_IMAGE_SUFFIXES = frozenset({*_IMAGE_SUFFIXES_SHOWN, ".jpeg"})
_MAX_IMAGE_BYTES = 10 * 1024 * 1024


@dataclasses.dataclass(frozen=True)
class ChangeGlyph:
    """How the proposal panel shows a change: a glyph in its mark's colour in place of the
    summary's leading verb."""

    glyph: str
    mark: layout.Mark
    verbs: tuple[str, ...]
    """Leading words of the operation's summaries that the glyph replaces."""


@dataclasses.dataclass(frozen=True)
class ChangeLine:
    glyph: ChangeGlyph
    verb: str
    """The words the glyph replaces, for screen readers."""
    rest: str


CHANGE_GLYPHS: dict[str, ChangeGlyph] = {
    "create_branch": ChangeGlyph("+", layout.Mark.NEW, ("Add",)),
    "restore_branch": ChangeGlyph("↺", layout.Mark.NEW, ("Restore",)),
    "prune_branch": ChangeGlyph("✂", layout.Mark.PRUNED, ("Prunes", "Prune")),
    "reparent_branch": ChangeGlyph("↳", layout.Mark.MOVED, ("Move",)),
    "move_branch": ChangeGlyph("↕", layout.Mark.MOVED, ("Move",)),
    "edit_title": ChangeGlyph("✎", layout.Mark.CHANGED, ("Rename",)),
    "edit_goal": ChangeGlyph("✎", layout.Mark.CHANGED, ("Set",)),
    "edit_details": ChangeGlyph("✎", layout.Mark.CHANGED, ("Replace", "Add to")),
    "set_status": ChangeGlyph("■", layout.Mark.CHANGED, ("Set",)),
    "edit_estimate": ChangeGlyph("◔", layout.Mark.CHANGED, ("Set", "Clear")),
    "attach_document": ChangeGlyph("📎", layout.Mark.CHANGED, ("Attach",)),
}


_UNKNOWN_CHANGE = ChangeGlyph("•", layout.Mark.CHANGED, ())


def _change_line(operation: str, summary: str) -> ChangeLine:
    """``summary`` as the panel shows it: the glyph instead of its leading verb."""
    glyph = CHANGE_GLYPHS.get(operation, _UNKNOWN_CHANGE)
    for verb in glyph.verbs:
        if summary.startswith(f"{verb} "):
            return ChangeLine(glyph, verb, summary[len(verb) + 1 :])
    return ChangeLine(glyph, glyph.glyph, summary)


def _is_local_or_ip(hostname: str) -> bool:
    if hostname == "localhost":
        return True
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return True


def _guard_request(request: flask.Request) -> None:
    """Refuse requests a website other than this UI could make.

    - The ``Host`` must be ``localhost`` or an IP address: DNS rebinding (an attacker's
      domain resolving to this machine) needs a domain name, and would otherwise make the
      attacker's page same-origin with this UI.
    - Changes (non-GET) must come from htmx (``HX-Request``, a header a plain cross-site
      form cannot set) and, when the browser sends an ``Origin``, from this UI's origin.
    """
    if not _is_local_or_ip(urllib.parse.urlsplit(f"//{request.host}").hostname or ""):
        flask.abort(403)
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    if request.headers.get("HX-Request") != "true":
        flask.abort(403)
    origin = request.headers.get("Origin")
    if origin is not None and origin.rstrip("/") != request.host_url.rstrip("/"):
        flask.abort(403)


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


DEFAULT_PORT = 8765


class PortInUseError(Exception):
    def __init__(self, port: int) -> None:
        super().__init__(f"port {port} is in use")
        self.port = port


def bind(
    database: pathlib.Path, host: str, port: int | None
) -> werkzeug.serving.BaseWSGIServer:
    """Bind the web UI's server on ``port``; without one, on ``DEFAULT_PORT`` or, if that is
    in use, on a free port. The caller serves it with ``serve_forever``.

    The server never runs in debug mode, whatever ``FLASK_DEBUG`` says: the UI has no auth.

    In the child of ``serve``'s reloader it serves on the socket its parent bound.

    Raises
    ------
    PortInUseError
        ``port`` was given and is in use.
    """
    app = create_app(database)
    app.debug = False
    if werkzeug.serving.is_running_from_reloader():
        return werkzeug.serving.make_server(
            host, 0, app, threaded=True, fd=int(os.environ["WERKZEUG_SERVER_FD"])
        )
    try:
        listening = _listen(host, DEFAULT_PORT if port is None else port)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        if port is not None:
            raise PortInUseError(port) from error
        listening = _listen(host, 0)
    with listening:
        return werkzeug.serving.make_server(
            host, listening.getsockname()[1], app, threaded=True, fd=listening.fileno()
        )


def serve(server: werkzeug.serving.BaseWSGIServer, *, reload: bool) -> None:
    """Serve ``server`` until stopped. With ``reload``, restart on a change to a loaded
    module or a template: this process watches and a child process serves on the same
    socket, so the URL stays the same.
    """
    if not reload:
        server.serve_forever()
        return
    server.socket.set_inheritable(True)
    os.environ["WERKZEUG_SERVER_FD"] = str(server.fileno())
    templates = pathlib.Path(__file__).parent / "templates"
    _reloader.run_with_reloader(
        server.serve_forever,
        extra_files=[str(path) for path in templates.rglob("*") if path.is_file()],
    )


def _listen(host: str, port: int) -> socket.socket:
    """Listen on ``port``; raise ``EADDRINUSE`` when a server already answers there.

    The answer check catches what ``SO_REUSEADDR`` lets through on macOS: a bind on
    127.0.0.1 succeeds while another server listens on 0.0.0.0, and the reverse.
    """
    if port and _answers(host, port):
        raise OSError(errno.EADDRINUSE, f"port {port} is in use")
    family = werkzeug.serving.select_address_family(host, port)
    return socket.create_server((host, port), family=family)


def _answers(host: str, port: int) -> bool:
    target = {"0.0.0.0": "127.0.0.1", "::": "::1", "": "127.0.0.1"}.get(host, host)
    try:
        socket.create_connection((target, port), timeout=0.5).close()
    except OSError:
        return False
    return True
