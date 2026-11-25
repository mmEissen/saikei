"""Agent working time: spans of Claude Code turns, credited to the focus branch.

Spans are written with Core statements on the session's connection, never as ORM objects:
``history`` records only ORM changes, so undo never touches recorded time.
"""

import datetime
import typing

import sqlalchemy
import sqlalchemy.orm

from saikei import models

_span = typing.cast("sqlalchemy.Table", models.WorkSpan.__table__)
_branch = typing.cast("sqlalchemy.Table", models.Branch.__table__)


def focus_id(session: sqlalchemy.orm.Session) -> int | None:
    """The branch being worked on: a doing branch below the trunk without a doing child,
    the highest priority one if there are several (pruning sets doing back to todo)."""
    child = _branch.alias("child")
    doing_child = (
        sqlalchemy.select(child.c.id)
        .where(
            child.c.parent_id == _branch.c.id,
            child.c.status == models.Status.DOING.value,
        )
        .exists()
    )
    return session.connection().scalar(
        sqlalchemy.select(_branch.c.id)
        .where(
            _branch.c.status == models.Status.DOING.value,
            _branch.c.parent_id.is_not(None),
            ~doing_child,
        )
        .order_by(_branch.c.rank, _branch.c.id)
        .limit(1)
    )


def _unconfirmed(session_id: str) -> sqlalchemy.ColumnElement[bool]:
    return sqlalchemy.and_(_span.c.session_id == session_id, ~_span.c.confirmed)


def start_turn(session: sqlalchemy.orm.Session, session_id: str) -> None:
    """Open a span on the focus for a new turn of ``session_id``.

    Spans left unconfirmed by an earlier turn ended without a Stop (interrupted): its end is
    unknown, so they are dropped rather than counted.
    """
    connection = session.connection()
    connection.execute(sqlalchemy.delete(_span).where(_unconfirmed(session_id)))
    focus = focus_id(session)
    if focus is not None:
        connection.execute(
            sqlalchemy.insert(_span).values(
                branch_id=focus, session_id=session_id, started_at=models.utc_now()
            )
        )


def end_turn(session: sqlalchemy.orm.Session, session_id: str) -> None:
    """Close the open span of ``session_id`` and confirm the turn's spans: they count now."""
    connection = session.connection()
    connection.execute(
        sqlalchemy.update(_span)
        .where(_unconfirmed(session_id), _span.c.ended_at.is_(None))
        .values(ended_at=models.utc_now())
    )
    connection.execute(
        sqlalchemy.update(_span).where(_unconfirmed(session_id)).values(confirmed=True)
    )


def follow_focus(session: sqlalchemy.orm.Session) -> None:
    """Move running turns to the current focus: close each open span on another branch and,
    if there is a focus, continue the turn there.

    Registered before each commit of a locked session, so every write that changes statuses
    (CLI, web, undo and redo) credits the rest of the turn to the right branch.
    """
    session.flush()
    connection = session.connection()
    focus = focus_id(session)
    moved = connection.execute(
        sqlalchemy.select(_span.c.id, _span.c.session_id).where(
            _span.c.ended_at.is_(None),
            sqlalchemy.true() if focus is None else _span.c.branch_id != focus,
        )
    ).all()
    if not moved:
        return
    now = models.utc_now()
    connection.execute(
        sqlalchemy.update(_span)
        .where(_span.c.id.in_([row.id for row in moved]))
        .values(ended_at=now)
    )
    if focus is not None:
        connection.execute(
            sqlalchemy.insert(_span),
            [
                {"branch_id": focus, "session_id": row.session_id, "started_at": now}
                for row in moved
            ],
        )


def worked(session: sqlalchemy.orm.Session, branch_id: int) -> datetime.timedelta:
    """Agent time on ``branch_id`` and every branch below it, pruned ones included: confirmed
    spans only."""
    connection = session.connection()
    children: dict[int, list[int]] = {}
    for row in connection.execute(sqlalchemy.select(_branch.c.id, _branch.c.parent_id)):
        if row.parent_id is not None:
            children.setdefault(row.parent_id, []).append(row.id)
    subtree, pending = set[int](), [branch_id]
    while pending:
        current = pending.pop()
        subtree.add(current)
        pending.extend(children.get(current, []))
    rows = connection.execute(
        sqlalchemy.select(_span.c.started_at, _span.c.ended_at).where(
            _span.c.branch_id.in_(subtree), _span.c.confirmed
        )
    )
    return sum((row.ended_at - row.started_at for row in rows), datetime.timedelta())
