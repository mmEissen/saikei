"""What the user changed on a session's branch since the session was last told.

The undo history (``models.Change``) and the comments already record every change; a
``models.SessionCursor`` keeps the newest ids a session has been told about. Cursors are
written with Core statements, never as ORM objects: ``history`` records only ORM changes,
so undo never touches them.
"""

import dataclasses
import os
import typing

import sqlalchemy
import sqlalchemy.dialects.sqlite
import sqlalchemy.orm

from saikei import db, models, ownership

FIELDS = ("title", "goal", "details", "estimate", "status")
"""The branch's own columns that are reported, in the order they are named."""

DOCUMENTS = ("design", "plan")
"""The documents whose state is reported, in the order they are named."""

_cursor = typing.cast("sqlalchemy.Table", models.SessionCursor.__table__)


@dataclasses.dataclass
class _Child:
    added: bool = False
    pruned: bool = False
    status: str | None = None


def start_cursor(session: sqlalchemy.orm.Session, session_id: str) -> None:
    """Start telling ``session_id`` about changes made from now on; keep an existing cursor."""
    change_id, comment_id = _newest(session)
    session.connection().execute(
        sqlalchemy.dialects.sqlite.insert(_cursor)
        .values(session_id=session_id, change_id=change_id, comment_id=comment_id)
        .on_conflict_do_nothing()
    )


class NotSessionBranchError(Exception):
    def __init__(self, branch_id: int) -> None:
        super().__init__(f"branch {branch_id} is not this session's branch")


def note(engine: sqlalchemy.Engine, session_id: str) -> str | None:
    """Return the line that tells ``session_id`` what the user changed on its branch since
    it was last told, and move its cursor past those changes.

    Reported: the user's (not undone) changes to the branch's ``FIELDS``, the user's
    decisions on its design and plan, the user's new comments in its threads, and its
    children added, pruned or with a new status. ``None`` when nothing is new, or while
    ``await_note`` waits for it (the wait reports them). A session that holds no branch
    is told only that the user gave its branch to the session of an owned ancestor. A session without a cursor gets one at the newest changes and is told
    nothing.
    """
    with db.locked_session(engine) as session:
        branch_id = _session_branch(session, session_id)
        if branch_id is None:
            line = _replaced(session, session_id)
            session.commit()
            return line
        if _cursor_of(session, session_id) is None:
            start_cursor(session, session_id)
            session.commit()
            return None
        if _waiting(session, session_id):
            return None
        line = _take(session, session_id, branch_id, events_only=False)
        session.commit()
    return line


def await_note(
    engine: sqlalchemy.Engine,
    session_id: str,
    branch_id: int,
    *,
    poll_seconds: float = 0.5,
) -> str:
    """Wait until the user decides on the branch's design or plan or comments on it, then
    return ``note``'s line (with everything else new) and move the cursor.

    Returns at once if such an event is already past the cursor. While waiting, the
    session's cursor holds this process's pid, so the UI shows that the agent waits; it
    is cleared on every exit unless another wait has taken it over. No timeout.

    Raises
    ------
    NotSessionBranchError
        If ``branch_id`` is not the branch ``session_id`` holds.
    """
    pid = os.getpid()
    with engine.connect() as watcher:
        version = db.data_version(watcher)
        with db.locked_session(engine) as session:
            if _session_branch(session, session_id) != branch_id:
                raise NotSessionBranchError(branch_id)
            start_cursor(session, session_id)
            line = _take(session, session_id, branch_id, events_only=True)
            if line is None:
                _set_awaiting(session, session_id, pid, None)
            session.commit()
        if line is not None:
            return line
        try:
            while True:
                version = db.wait_for_commit(watcher, version, poll_seconds)
                with db.locked_session(engine) as session:
                    line = _take(session, session_id, branch_id, events_only=True)
                    session.commit()
                if line is not None:
                    return line
        finally:
            with db.locked_session(engine) as session:
                _set_awaiting(session, session_id, None, pid)
                session.commit()


def _replaced(session: sqlalchemy.orm.Session, session_id: str) -> str | None:
    """The line telling ``session_id`` that the user's changes since its cursor unlinked
    it from branches now below an owned branch; moves the cursor."""
    cursor = _cursor_of(session, session_id)
    if cursor is None:
        return None
    entries = session.scalars(
        sqlalchemy.select(models.Change)
        .where(
            models.Change.id > cursor[0],
            models.Change.actor == models.Actor.USER,
            models.Change.undone.is_(False),
        )
        .order_by(models.Change.id)
    )
    unlinked: list[int] = []
    for entry in entries:
        for row in entry.rows:
            before = typing.cast("dict[str, object] | None", row["before"])
            after = typing.cast("dict[str, object] | None", row["after"])
            if (
                row["table"] == "branch"
                and before is not None
                and after is not None
                and before.get("session_id") == session_id
                and after.get("session_id") is None
            ):
                unlinked.append(typing.cast("int", before["id"]))
    change_id, comment_id = _newest(session)
    session.connection().execute(
        sqlalchemy.update(_cursor)
        .where(_cursor.c.session_id == session_id)
        .values(change_id=change_id, comment_id=comment_id)
    )
    parts: list[str] = []
    for branch_id in unlinked:
        owner = ownership.owned_ancestor(session, branch_id)
        if owner is not None:
            parts.append(
                f"#{branch_id} now belongs to the session of #{owner}; stop work on it."
            )
    return " ".join(parts) or None


def _session_branch(session: sqlalchemy.orm.Session, session_id: str) -> int | None:
    return session.scalar(
        sqlalchemy.select(models.Branch.id).where(
            models.Branch.session_id == session_id
        )
    )


def _cursor_of(
    session: sqlalchemy.orm.Session, session_id: str
) -> tuple[int, int] | None:
    """The session's cursor as (change id, comment id)."""
    row = session.execute(
        sqlalchemy.select(_cursor.c.change_id, _cursor.c.comment_id).where(
            _cursor.c.session_id == session_id
        )
    ).first()
    return None if row is None else (row.change_id, row.comment_id)


def _waiting(session: sqlalchemy.orm.Session, session_id: str) -> bool:
    """Whether a live ``await_note`` holds the session's cursor."""
    pid = session.scalar(
        sqlalchemy.select(_cursor.c.awaiting_pid).where(
            _cursor.c.session_id == session_id
        )
    )
    return pid is not None and db.process_alive(pid)


def _set_awaiting(
    session: sqlalchemy.orm.Session,
    session_id: str,
    pid: int | None,
    only_if: int | None,
) -> None:
    statement = sqlalchemy.update(_cursor).where(_cursor.c.session_id == session_id)
    if only_if is not None:
        statement = statement.where(_cursor.c.awaiting_pid == only_if)
    session.connection().execute(statement.values(awaiting_pid=pid))


def _take(
    session: sqlalchemy.orm.Session,
    session_id: str,
    branch_id: int,
    *,
    events_only: bool,
) -> str | None:
    """The note line past the cursor, moving the cursor; with ``events_only``, ``None``
    and the cursor kept unless a decision or user comment is among the changes."""
    cursor = _cursor_of(session, session_id)
    if cursor is None:
        return None
    change_after, comment_after = cursor
    fields, children = _changes(session, branch_id, change_after)
    current = _documents_now(session, branch_id)
    decisions = _decisions(_seen_of(session, session_id), current)
    comments = _comments(session, branch_id, comment_after)
    if events_only and not (decisions or comments):
        return None
    change_id, comment_id = _newest(session)
    session.connection().execute(
        sqlalchemy.update(_cursor)
        .where(_cursor.c.session_id == session_id)
        .values(change_id=change_id, comment_id=comment_id)
    )
    _set_seen(session, session_id, current)
    parts = fields + decisions + comments + children
    if not parts:
        return None
    return (
        f"Since your last turn the user changed #{branch_id}: {'; '.join(parts)}. "
        f"Run bonsai show {branch_id}."
    )


def _newest(session: sqlalchemy.orm.Session) -> tuple[int, int]:
    change_id = session.scalar(sqlalchemy.select(sqlalchemy.func.max(models.Change.id)))
    comment_id = session.scalar(
        sqlalchemy.select(sqlalchemy.func.max(models.Comment.id))
    )
    return change_id or 0, comment_id or 0


def _changes(
    session: sqlalchemy.orm.Session, branch_id: int, after: int
) -> tuple[list[str], list[str]]:
    entries = session.scalars(
        sqlalchemy.select(models.Change)
        .where(
            models.Change.id > after,
            models.Change.actor == models.Actor.USER,
            models.Change.undone.is_(False),
        )
        .order_by(models.Change.id)
    )
    fields: set[str] = set()
    children: dict[int, _Child] = {}
    for entry in entries:
        for row in entry.rows:
            if row["table"] != "branch":
                continue
            key = typing.cast("dict[str, object]", row["key"])
            before = typing.cast("dict[str, object] | None", row["before"])
            after_image = typing.cast("dict[str, object] | None", row["after"])
            if key["id"] == branch_id:
                if before is not None and after_image is not None:
                    fields.update(f for f in FIELDS if before[f] != after_image[f])
                continue
            images = [image for image in (before, after_image) if image is not None]
            if not any(image["parent_id"] == branch_id for image in images):
                continue
            child = children.setdefault(typing.cast("int", key["id"]), _Child())
            if before is None:
                child.added = True
            elif after_image is not None:
                if before["pruned_at"] is None and after_image["pruned_at"] is not None:
                    child.pruned = True
                if before["status"] != after_image["status"]:
                    child.status = typing.cast("str", after_image["status"])
    field_parts = [", ".join(f for f in FIELDS if f in fields)] if fields else []
    parts: list[str] = []
    for child_id in sorted(children):
        child = children[child_id]
        if child.added:
            parts.append(f"child #{child_id} added")
        if child.pruned:
            parts.append(f"child #{child_id} pruned")
        if child.status is not None:
            parts.append(f"child #{child_id} now {child.status}")
    return field_parts, parts


def _decisions(seen: dict[str, str], current: dict[str, str]) -> list[str]:
    """What happened to the design and plan since the session last knew their states
    (``document_seen``): the user's decisions, and their undo and redo."""
    found: list[str] = []
    for document in DOCUMENTS:
        now = current[document]
        if now == seen[document]:
            continue
        state, _, build = now.partition(":")
        if state == models.DocumentState.APPROVED.value:
            found.append(
                f"{document} approved: {build}" if build else f"{document} approved"
            )
        elif state == models.DocumentState.CHANGES.value:
            found.append(f"{document}: changes requested")
        elif state == models.DocumentState.WAITING.value:
            found.append(f"{document} waiting for approval again")
        else:
            found.append(f"{document} removed")
    return found


def document_seen(
    state: models.DocumentState | None, build: models.BuildMode | None
) -> str:
    """A document's state as a session's cursor stores it: empty when none is attached."""
    if state is None:
        return ""
    return state.value if build is None else f"{state.value}:{build.value}"


def mark_seen(
    session: sqlalchemy.orm.Session, branch: models.Branch, document: models.Document
) -> None:
    """Record that the session holding ``branch`` knows ``document``'s current state (it
    attached it), so it is not reported back to it."""
    if branch.session_id is None:
        return
    column = _cursor.c[f"{document.value}_seen"]
    value = (
        document_seen(branch.design_state, None)
        if document == models.Document.DESIGN
        else document_seen(branch.plan_state, branch.plan_build)
    )
    session.connection().execute(
        sqlalchemy.update(_cursor)
        .where(_cursor.c.session_id == branch.session_id)
        .values({column: value})
    )


def _documents_now(session: sqlalchemy.orm.Session, branch_id: int) -> dict[str, str]:
    branch = session.get(models.Branch, branch_id)
    if branch is None:
        return dict.fromkeys(DOCUMENTS, "")
    return {
        "design": document_seen(branch.design_state, None),
        "plan": document_seen(branch.plan_state, branch.plan_build),
    }


def _seen_of(session: sqlalchemy.orm.Session, session_id: str) -> dict[str, str]:
    """The document states the session last knew; empty (none attached) before it was
    told of any."""
    row = session.execute(
        sqlalchemy.select(_cursor.c.design_seen, _cursor.c.plan_seen).where(
            _cursor.c.session_id == session_id
        )
    ).first()
    if row is None:
        return dict.fromkeys(DOCUMENTS, "")
    return {"design": row.design_seen or "", "plan": row.plan_seen or ""}


def _set_seen(
    session: sqlalchemy.orm.Session, session_id: str, current: dict[str, str]
) -> None:
    session.connection().execute(
        sqlalchemy.update(_cursor)
        .where(_cursor.c.session_id == session_id)
        .values(design_seen=current["design"], plan_seen=current["plan"])
    )


def _comments(session: sqlalchemy.orm.Session, branch_id: int, after: int) -> list[str]:
    threads = session.scalars(
        sqlalchemy.select(models.Comment.thread_id)
        .join(models.Thread, models.Thread.id == models.Comment.thread_id)
        .where(
            models.Thread.branch_id == branch_id,
            models.Comment.author == models.Actor.USER,
            models.Comment.id > after,
        )
        .distinct()
        .order_by(models.Comment.thread_id)
    )
    return [f"new comment in thread {thread}" for thread in threads]
