"""Agent working time: spans of Claude Code turns, credited to the focus branch.

Spans are written with Core statements on the session's connection, never as ORM objects:
``history`` records only ORM changes, so undo never touches recorded time.
"""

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


def _open(session_id: str) -> sqlalchemy.ColumnElement[bool]:
    return sqlalchemy.and_(_span.c.session_id == session_id, _span.c.ended_at.is_(None))


def start_turn(session: sqlalchemy.orm.Session, session_id: str) -> None:
    """Open a span on the focus for a new turn of ``session_id``.

    A span still open from an earlier turn ended without a Stop (interrupted): its end is
    unknown, so it is dropped rather than counted.
    """
    connection = session.connection()
    connection.execute(sqlalchemy.delete(_span).where(_open(session_id)))
    focus = focus_id(session)
    if focus is not None:
        connection.execute(
            sqlalchemy.insert(_span).values(
                branch_id=focus, session_id=session_id, started_at=models.utc_now()
            )
        )


def end_turn(session: sqlalchemy.orm.Session, session_id: str) -> None:
    """Close the open spans of ``session_id``."""
    session.connection().execute(
        sqlalchemy.update(_span)
        .where(_open(session_id))
        .values(ended_at=models.utc_now())
    )
