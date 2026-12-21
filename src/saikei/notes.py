"""What the user changed on a session's branch since the session was last told.

The undo history (``models.Change``) and the comments already record every change; a
``models.SessionCursor`` keeps the newest ids a session has been told about. Cursors are
written with Core statements, never as ORM objects: ``history`` records only ORM changes,
so undo never touches them.
"""

import collections.abc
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
_seen = typing.cast("sqlalchemy.Table", models.DocumentSeen.__table__)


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
    session.flush()
    baseline(session, session_id)


def baseline(session: sqlalchemy.orm.Session, session_id: str) -> None:
    """Record the current design and plan states of each branch of the owned branch of
    ``session_id`` that it has no seen states for: from now on their changes are news."""
    for branch_id in ownership.scope(session, session_id):
        current = _documents_now(session, branch_id)
        session.connection().execute(
            sqlalchemy.dialects.sqlite.insert(_seen)
            .values(session_id=session_id, branch_id=branch_id, **current)
            .on_conflict_do_nothing()
        )


class NotSessionBranchError(Exception):
    def __init__(self, branch_id: int) -> None:
        super().__init__(f"branch {branch_id} is not this session's branch")


def note(engine: sqlalchemy.Engine, session_id: str) -> str | None:
    """Return the line that tells ``session_id`` what the user changed on its branch since
    it was last told, and move its cursor past those changes.

    Reported, for the branch and, if it is owned, each of its descendants: the user's (not
    undone) changes to its ``FIELDS``, the user's decisions on its design and plan, the
    user's new comments in its threads, and its children added, pruned or with a new
    status. ``None`` when nothing is new, or while ``await_note`` waits for it (the wait
    reports them). A session that holds no branch is told only that the user gave its
    branch to the session of an owned ancestor. A session without a cursor gets one at
    the newest changes and is told nothing.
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
        line = _take(
            session,
            session_id,
            _reported(session, session_id, branch_id),
            events_only=False,
        )
        session.commit()
    return line


def _reported(
    session: sqlalchemy.orm.Session, session_id: str, branch_id: int
) -> list[int]:
    """The branches whose changes ``session_id`` hears of: its branch first, then, if it
    is owned, its descendants by id."""
    rest = ownership.scope(session, session_id) - {branch_id}
    return [branch_id, *sorted(rest)]


def await_note(
    engine: sqlalchemy.Engine,
    session_id: str,
    branch_id: int,
    *,
    poll_seconds: float = 0.5,
) -> str:
    """Wait until the user decides on the branch's design or plan or comments on it, then
    return ``note``'s line (with everything else new) and move the cursor.

    Also returns when the branch leaves the session's reported branches (pruned, or moved
    out of its owned branch). Returns at once if such an event is already past the
    cursor. While waiting, the
    session's cursor holds this process's pid, so the UI shows that the agent waits; it
    is cleared on every exit unless another wait has taken it over. No timeout.

    Raises
    ------
    NotSessionBranchError
        If ``branch_id`` is neither the branch ``session_id`` holds nor, if that is
        owned, one of its descendants.
    """
    pid = os.getpid()
    with engine.connect() as watcher:
        version = db.data_version(watcher)
        with db.locked_session(engine) as session:
            own = _session_branch(session, session_id)
            if own is None or branch_id not in _reported(session, session_id, own):
                raise NotSessionBranchError(branch_id)
            start_cursor(session, session_id)
            line = _take(
                session,
                session_id,
                _reported(session, session_id, own),
                events_only=True,
                events_branch=branch_id,
            )
            if line is None:
                _set_awaiting(session, session_id, pid, None)
            session.commit()
        if line is not None:
            return line
        try:
            while True:
                version = db.wait_for_commit(watcher, version, poll_seconds)
                with db.locked_session(engine) as session:
                    line = _take(
                        session,
                        session_id,
                        _reported(session, session_id, own),
                        events_only=True,
                        events_branch=branch_id,
                    )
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
    branch_ids: list[int],
    *,
    events_only: bool,
    events_branch: int | None = None,
) -> str | None:
    """The note line past the cursor, one sentence per branch of ``branch_ids`` with news,
    moving the cursor; with ``events_only``, ``None`` and the cursor kept unless a decision
    or user comment is among the changes of ``events_branch`` (default: any branch), or
    ``events_branch`` is no longer among ``branch_ids``."""
    cursor = _cursor_of(session, session_id)
    if cursor is None:
        return None
    change_after, comment_after = cursor
    entries = list(
        session.scalars(
            sqlalchemy.select(models.Change)
            .where(
                models.Change.id > change_after,
                models.Change.actor == models.Actor.USER,
                models.Change.undone.is_(False),
            )
            .order_by(models.Change.id)
        )
    )
    news: list[tuple[int, list[str]]] = []
    events = False
    states: dict[int, dict[str, str]] = {}
    reported = frozenset(branch_ids)
    for branch_id in branch_ids:
        fields, children = _changes(entries, branch_id, reported)
        current = _documents_now(session, branch_id)
        states[branch_id] = current
        decisions = _decisions(
            _seen_of(session, session_id, branch_id, current), current
        )
        comments = _comments(session, branch_id, comment_after)
        if (decisions or comments) and events_branch in (None, branch_id):
            events = True
        news.append((branch_id, fields + decisions + comments + children))
    if events_branch is not None and events_branch not in branch_ids:
        events = True
    if events_only and not events:
        return None
    change_id, comment_id = _newest(session)
    session.connection().execute(
        sqlalchemy.update(_cursor)
        .where(_cursor.c.session_id == session_id)
        .values(change_id=change_id, comment_id=comment_id)
    )
    for branch_id, current in states.items():
        _set_seen(session, session_id, branch_id, current)
    sentences = [
        f"Since your last turn the user changed #{branch_id}: {'; '.join(parts)}. "
        f"Run bonsai show {branch_id}."
        for branch_id, parts in news
        if parts
    ]
    return " ".join(sentences) or None


def _newest(session: sqlalchemy.orm.Session) -> tuple[int, int]:
    change_id = session.scalar(sqlalchemy.select(sqlalchemy.func.max(models.Change.id)))
    comment_id = session.scalar(
        sqlalchemy.select(sqlalchemy.func.max(models.Comment.id))
    )
    return change_id or 0, comment_id or 0


def _changes(
    entries: list[models.Change],
    branch_id: int,
    reported: collections.abc.Set[int],
) -> tuple[list[str], list[str]]:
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
        if child.status is not None and child_id not in reported:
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
    """Record that the session working on ``branch`` (``ownership.owner_session``) knows
    ``document``'s current state (it attached it), so it is not reported back to it."""
    session_id = ownership.owner_session(session, branch.id)
    if session_id is None:
        return
    value = (
        document_seen(branch.design_state, None)
        if document == models.Document.DESIGN
        else document_seen(branch.plan_state, branch.plan_build)
    )
    session.connection().execute(
        sqlalchemy.dialects.sqlite.insert(_seen)
        .values(session_id=session_id, branch_id=branch.id, **{document.value: value})
        .on_conflict_do_update(
            index_elements=["session_id", "branch_id"], set_={document.value: value}
        )
    )


def _documents_now(session: sqlalchemy.orm.Session, branch_id: int) -> dict[str, str]:
    branch = session.get(models.Branch, branch_id)
    if branch is None:
        return dict.fromkeys(DOCUMENTS, "")
    return {
        "design": document_seen(branch.design_state, None),
        "plan": document_seen(branch.plan_state, branch.plan_build),
    }


def _seen_of(
    session: sqlalchemy.orm.Session,
    session_id: str,
    branch_id: int,
    current: dict[str, str],
) -> dict[str, str]:
    """The document states of the branch the session last knew; the ``current`` ones
    (nothing to report) the first time the session looks at the branch."""
    row = session.execute(
        sqlalchemy.select(_seen.c.design, _seen.c.plan).where(
            _seen.c.session_id == session_id, _seen.c.branch_id == branch_id
        )
    ).first()
    if row is None:
        _set_seen(session, session_id, branch_id, current)
        return current
    return {"design": row.design, "plan": row.plan}


def _set_seen(
    session: sqlalchemy.orm.Session,
    session_id: str,
    branch_id: int,
    current: dict[str, str],
) -> None:
    session.connection().execute(
        sqlalchemy.dialects.sqlite.insert(_seen)
        .values(session_id=session_id, branch_id=branch_id, **current)
        .on_conflict_do_update(index_elements=["session_id", "branch_id"], set_=current)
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
