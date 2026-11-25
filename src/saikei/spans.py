"""Agent working time and tokens: spans of Claude Code turns, credited to the focus branch.

Spans are written with Core statements on the session's connection, never as ORM objects:
``history`` records only ORM changes, so undo never touches recorded time.
"""

import datetime
import logging
import pathlib
import typing

import sqlalchemy
import sqlalchemy.orm

from saikei import models, prices, transcript

_logger = logging.getLogger(__name__)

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


def end_turn(
    session: sqlalchemy.orm.Session,
    session_id: str,
    transcript_path: pathlib.Path | None = None,
) -> None:
    """Close the open span of ``session_id`` and confirm the turn's spans: they count now.

    With ``transcript_path``, each span also gets the token counts and cost of the
    transcript's messages in it. If the transcript cannot be read, they stay ``None`` (not
    measured).
    """
    connection = session.connection()
    connection.execute(
        sqlalchemy.update(_span)
        .where(_unconfirmed(session_id), _span.c.ended_at.is_(None))
        .values(ended_at=models.utc_now())
    )
    if transcript_path is not None:
        # Tokens are extra: if recording them fails, the turn's time still counts.
        savepoint = connection.begin_nested()
        try:
            _record_tokens(connection, session_id, transcript_path)
        except OSError:
            savepoint.rollback()
            _logger.warning("could not read transcript path=%s", transcript_path)
        except Exception:
            savepoint.rollback()
            _logger.exception("could not record tokens path=%s", transcript_path)
        else:
            savepoint.commit()
    connection.execute(
        sqlalchemy.update(_span).where(_unconfirmed(session_id)).values(confirmed=True)
    )


def _record_tokens(
    connection: sqlalchemy.Connection, session_id: str, transcript_path: pathlib.Path
) -> None:
    """Give each message of the turn to the span whose window holds its timestamp (the
    earlier one on a split boundary) and store each span's sums. A span's cost is ``None``
    if one of its messages has a model without a price."""
    turn = connection.execute(
        sqlalchemy.select(_span.c.id, _span.c.started_at, _span.c.ended_at)
        .where(_unconfirmed(session_id))
        .order_by(_span.c.started_at, _span.c.id)
    ).all()
    if not turn:
        return
    messages = transcript.read_messages(transcript_path, turn[0].started_at)
    usage = {span.id: transcript.Usage() for span in turn}
    cost: dict[int, float | None] = {span.id: 0.0 for span in turn}
    unpriced = set[str]()
    for message in messages:
        for span in turn:
            if span.started_at <= message.timestamp <= span.ended_at:
                usage[span.id] += message.usage
                message_cost = prices.message_cost(message)
                if message_cost is None:
                    unpriced.add(message.model)
                    cost[span.id] = None
                elif (span_cost := cost[span.id]) is not None:
                    cost[span.id] = span_cost + message_cost
                break
    for model in sorted(unpriced):
        _logger.warning("no price for model=%s", model)
    for span_id, counts in usage.items():
        connection.execute(
            sqlalchemy.update(_span)
            .where(_span.c.id == span_id)
            .values(
                input_tokens=counts.input,
                cache_creation_tokens=counts.cache_creation,
                cache_read_tokens=counts.cache_read,
                output_tokens=counts.output,
                cost=cost[span_id],
            )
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
    rows = connection.execute(
        sqlalchemy.select(_span.c.started_at, _span.c.ended_at).where(
            _span.c.branch_id.in_(_subtree(connection, branch_id)), _span.c.confirmed
        )
    )
    return sum((row.ended_at - row.started_at for row in rows), datetime.timedelta())


def output_tokens(session: sqlalchemy.orm.Session, branch_id: int) -> int:
    """Output tokens on ``branch_id`` and every branch below it, pruned ones included:
    confirmed spans only, unmeasured spans count as 0."""
    connection = session.connection()
    total = connection.scalar(
        sqlalchemy.select(sqlalchemy.func.sum(_span.c.output_tokens)).where(
            _span.c.branch_id.in_(_subtree(connection, branch_id)), _span.c.confirmed
        )
    )
    return total or 0


def cost(session: sqlalchemy.orm.Session, branch_id: int) -> float:
    """API-equivalent dollars on ``branch_id`` and every branch below it, pruned ones
    included: confirmed spans only, spans without a cost count as 0."""
    connection = session.connection()
    total = connection.scalar(
        sqlalchemy.select(sqlalchemy.func.sum(_span.c.cost)).where(
            _span.c.branch_id.in_(_subtree(connection, branch_id)), _span.c.confirmed
        )
    )
    return total or 0.0


def _subtree(connection: sqlalchemy.Connection, branch_id: int) -> set[int]:
    children: dict[int, list[int]] = {}
    for row in connection.execute(sqlalchemy.select(_branch.c.id, _branch.c.parent_id)):
        if row.parent_id is not None:
            children.setdefault(row.parent_id, []).append(row.id)
    subtree, pending = set[int](), [branch_id]
    while pending:
        current = pending.pop()
        subtree.add(current)
        pending.extend(children.get(current, []))
    return subtree
