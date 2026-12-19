"""What the user changed on a session's branch since the session was last told.

The undo history (``models.Change``) and the comments already record every change; a
``models.SessionCursor`` keeps the newest ids a session has been told about. Cursors are
written with Core statements, never as ORM objects: ``history`` records only ORM changes,
so undo never touches them.
"""

import dataclasses
import typing

import sqlalchemy
import sqlalchemy.dialects.sqlite
import sqlalchemy.orm

from saikei import db, models

FIELDS = ("title", "goal", "details", "estimate", "status")
"""The branch's own columns that are reported, in the order they are named."""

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


def note(engine: sqlalchemy.Engine, session_id: str) -> str | None:
    """Return the line that tells ``session_id`` what the user changed on its branch since
    it was last told, and move its cursor past those changes.

    Reported: the user's (not undone) changes to the branch's ``FIELDS``, the user's new
    comments in its threads, and its children added, pruned or with a new status. ``None``
    when nothing is new or the session holds no branch. A session without a cursor gets
    one at the newest changes and is told nothing.
    """
    with db.locked_session(engine) as session:
        branch_id = session.scalar(
            sqlalchemy.select(models.Branch.id).where(
                models.Branch.session_id == session_id
            )
        )
        if branch_id is None:
            return None
        cursor = session.execute(
            sqlalchemy.select(_cursor.c.change_id, _cursor.c.comment_id).where(
                _cursor.c.session_id == session_id
            )
        ).first()
        if cursor is None:
            start_cursor(session, session_id)
            session.commit()
            return None
        fields, children = _changes(session, branch_id, cursor.change_id)
        parts = fields + _comments(session, branch_id, cursor.comment_id) + children
        change_id, comment_id = _newest(session)
        session.connection().execute(
            sqlalchemy.update(_cursor)
            .where(_cursor.c.session_id == session_id)
            .values(change_id=change_id, comment_id=comment_id)
        )
        session.commit()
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
