"""Agent working time and tokens: spans of Claude Code turns, credited to the branch the
session works on (the deepest doing branch in its owned branch, else the branch it claimed,
``models.Branch.session_id``), and agent spans holding a subagent's tokens on the branches
of its doing path, else on the branch it was spawned for. A session without a branch
records nothing.

Spans are written with Core statements on the session's connection, never as ORM objects:
``history`` records only ORM changes, so undo never touches recorded time.
"""

import datetime
import logging
import pathlib
import typing

import sqlalchemy
import sqlalchemy.orm

from saikei import models, ownership, prices, transcript

_logger = logging.getLogger(__name__)

_span = typing.cast("sqlalchemy.Table", models.WorkSpan.__table__)
_branch = typing.cast("sqlalchemy.Table", models.Branch.__table__)
_path = typing.cast("sqlalchemy.Table", models.PathChange.__table__)


def _target(session: sqlalchemy.orm.Session, session_id: str) -> int | None:
    """The branch the main thread of ``session_id`` works on: the deepest branch on its
    doing path in its owned branch (``ownership.current``), else the branch it claimed, if
    any."""
    current = ownership.current(session, session_id)
    if current is not None:
        return current
    return session.connection().scalar(
        sqlalchemy.select(_branch.c.id).where(_branch.c.session_id == session_id)
    )


def _unconfirmed(session_id: str) -> sqlalchemy.ColumnElement[bool]:
    return sqlalchemy.and_(_span.c.session_id == session_id, ~_span.c.confirmed)


def start_turn(session: sqlalchemy.orm.Session, session_id: str) -> None:
    """Open a span for a new turn of ``session_id`` on its claimed branch, if any.

    Spans left unconfirmed by an earlier turn ended without a Stop (interrupted): discarded
    work is still work, so they are confirmed up to the turn's last measurement
    (``progress``), its known end. Time after it is dropped, even where a later claim
    closed or opened spans for the dead turn; a turn never measured is dropped whole.
    """
    connection = session.connection()
    last = connection.scalar(
        sqlalchemy.select(sqlalchemy.func.max(_span.c.measured_until)).where(
            _unconfirmed(session_id)
        )
    )
    if last is None:
        connection.execute(sqlalchemy.delete(_span).where(_unconfirmed(session_id)))
    else:
        connection.execute(
            sqlalchemy.delete(_span).where(
                _unconfirmed(session_id), _span.c.started_at >= last
            )
        )
        connection.execute(
            sqlalchemy.update(_span)
            .where(
                _unconfirmed(session_id),
                sqlalchemy.or_(_span.c.ended_at.is_(None), _span.c.ended_at > last),
            )
            .values(ended_at=last)
        )
        connection.execute(
            sqlalchemy.update(_span)
            .where(_unconfirmed(session_id))
            .values(confirmed=True)
        )
    target = _target(session, session_id)
    if target is not None:
        connection.execute(
            sqlalchemy.insert(_span).values(
                branch_id=target, session_id=session_id, started_at=models.utc_now()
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
    now = models.utc_now()
    connection.execute(
        sqlalchemy.update(_span)
        .where(_unconfirmed(session_id), _span.c.ended_at.is_(None))
        .values(ended_at=now)
    )
    if transcript_path is not None:
        _try_record_tokens(connection, session_id, transcript_path, now)
    connection.execute(
        sqlalchemy.update(_span).where(_unconfirmed(session_id)).values(confirmed=True)
    )


def progress(
    session: sqlalchemy.orm.Session, session_id: str, transcript_path: pathlib.Path
) -> None:
    """Measure the running turn of ``session_id`` so far: each of its spans gets the token
    counts and cost of the transcript's messages in it, and its open span is measured until
    now. A finished turn (confirmed by its Stop) is left as it is. If the transcript cannot
    be read, nothing changes."""
    connection = session.connection()
    now = models.utc_now()
    if _try_record_tokens(connection, session_id, transcript_path, now):
        connection.execute(
            sqlalchemy.update(_span)
            .where(_unconfirmed(session_id), _span.c.ended_at.is_(None))
            .values(measured_until=now)
        )


def _try_record_tokens(
    connection: sqlalchemy.Connection,
    session_id: str,
    transcript_path: pathlib.Path,
    until: datetime.datetime,
) -> bool:
    """``_record_tokens`` in a savepoint; whether it succeeded. Tokens are extra: if
    recording them fails, it is logged and the turn's time still counts."""
    savepoint = connection.begin_nested()
    try:
        _record_tokens(connection, session_id, transcript_path, until)
    except OSError:
        savepoint.rollback()
        _logger.warning("could not read transcript path=%s", transcript_path)
    except Exception:
        savepoint.rollback()
        _logger.exception("could not record tokens path=%s", transcript_path)
    else:
        savepoint.commit()
        return True
    return False


def _record_tokens(
    connection: sqlalchemy.Connection,
    session_id: str,
    transcript_path: pathlib.Path,
    until: datetime.datetime,
) -> None:
    """Give each message of the unconfirmed turn to the span whose window holds its
    timestamp (the earlier one on a split boundary; the open span's window ends at
    ``until``) and store each span's sums."""
    turn = connection.execute(
        sqlalchemy.select(_span.c.id, _span.c.started_at, _span.c.ended_at)
        .where(_unconfirmed(session_id))
        .order_by(_span.c.started_at, _span.c.id)
    ).all()
    if not turn:
        return
    messages = transcript.read_messages(transcript_path, turn[0].started_at)
    held: dict[int, list[transcript.Message]] = {span.id: [] for span in turn}
    for message in messages:
        for span in turn:
            if span.started_at <= message.timestamp <= (span.ended_at or until):
                held[span.id].append(message)
                break
    unpriced = set[str]()
    for span_id, span_messages in held.items():
        values, span_unpriced = _measure(span_messages)
        unpriced |= span_unpriced
        connection.execute(
            sqlalchemy.update(_span).where(_span.c.id == span_id).values(**values)
        )
    _warn_unpriced(unpriced)


def _measure(
    messages: list[transcript.Message],
) -> tuple[dict[str, int | float | None], set[str]]:
    """The span columns for ``messages`` (token sums and cost) and the models without a
    price. The cost is ``None`` if one of the messages has such a model."""
    usage = transcript.Usage()
    cost: float | None = 0.0
    unpriced = set[str]()
    for message in messages:
        usage += message.usage
        message_cost = prices.message_cost(message)
        if message_cost is None:
            unpriced.add(message.model)
            cost = None
        elif cost is not None:
            cost += message_cost
    values: dict[str, int | float | None] = {
        "input_tokens": usage.input,
        "cache_creation_tokens": usage.cache_creation,
        "cache_read_tokens": usage.cache_read,
        "output_tokens": usage.output,
        "cost": cost,
    }
    return values, unpriced


def _warn_unpriced(models_: set[str]) -> None:
    for model in sorted(models_):
        _logger.warning("no price for model=%s", model)


def record_agent(
    session: sqlalchemy.orm.Session,
    session_id: str,
    agent_id: str,
    transcript_path: pathlib.Path,
) -> None:
    """Store the tokens and cost of subagent ``agent_id`` of ``session_id`` from its
    transcript: one span per branch it worked on.

    A message goes to the branch of the agent's latest ``path_change`` at or before its
    timestamp (the deepest doing branch of the sub-tree it held then; a branch removed
    since is skipped). A message before the agent's first ``path_change`` goes to the
    branch it was spawned for: that of the session's turn span holding the time the agent
    got its prompt (the transcript's first timestamp; the later span on a split boundary),
    even if the turn has ended or the claim moved since: a background agent spawned at the
    end of a turn answers after its Stop. An agent spawned in an interrupted turn after its
    last measurement finds no span (that time was dropped); its messages before its first
    ``path_change`` are not recorded.
    Agent spans have zero duration, so they add no time, and count at once. Recording the
    same agent again replaces its spans. Nothing is recorded without messages or if the
    transcript cannot be read.
    """
    try:
        spawned_at = transcript.started_at(transcript_path)
        messages = transcript.read_messages(transcript_path, datetime.datetime.min)
    except OSError:
        _logger.warning("could not read transcript path=%s", transcript_path)
        return
    if spawned_at is None or not messages:
        return
    connection = session.connection()
    spawn_branch = connection.scalar(
        sqlalchemy.select(_span.c.branch_id)
        .where(
            _span.c.session_id == session_id,
            _span.c.agent_id.is_(None),
            _span.c.started_at <= spawned_at,
            sqlalchemy.or_(_span.c.ended_at.is_(None), _span.c.ended_at >= spawned_at),
        )
        .order_by(_span.c.started_at.desc(), _span.c.id.desc())
        .limit(1)
    )
    path = connection.execute(
        sqlalchemy.select(_path.c.at, _path.c.branch_id)
        .join(_branch, _branch.c.id == _path.c.branch_id)
        .where(_path.c.session_id == session_id, _path.c.agent_id == agent_id)
        .order_by(_path.c.id)
    ).all()
    held: dict[int, list[transcript.Message]] = {}
    for message in messages:
        branch_id = spawn_branch
        for change in path:
            if change.at <= message.timestamp:
                branch_id = change.branch_id
        if branch_id is not None:
            held.setdefault(branch_id, []).append(message)
    connection.execute(
        sqlalchemy.delete(_span).where(
            _span.c.session_id == session_id, _span.c.agent_id == agent_id
        )
    )
    unpriced = set[str]()
    for branch_id, branch_messages in held.items():
        values, branch_unpriced = _measure(branch_messages)
        unpriced |= branch_unpriced
        connection.execute(
            sqlalchemy.insert(_span).values(
                session_id=session_id,
                agent_id=agent_id,
                branch_id=branch_id,
                started_at=spawned_at,
                ended_at=spawned_at,
                confirmed=True,
                **values,
            )
        )
    _warn_unpriced(unpriced)


def claim(session: sqlalchemy.orm.Session, session_id: str, branch_id: int) -> None:
    """Open a span of ``session_id`` on ``branch_id``, which it just claimed, unless one of
    its spans is open: the claim comes from inside a turn, whose rest goes to the branch."""
    connection = session.connection()
    running = connection.scalar(
        sqlalchemy.select(_span.c.id).where(
            _span.c.session_id == session_id,
            _span.c.agent_id.is_(None),
            _span.c.ended_at.is_(None),
        )
    )
    if running is None:
        connection.execute(
            sqlalchemy.insert(_span).values(
                branch_id=branch_id, session_id=session_id, started_at=models.utc_now()
            )
        )


def follow_claims(session: sqlalchemy.orm.Session) -> None:
    """Record changed doing paths (``ownership.sync_paths``), then move running turns to
    the branch their session works on (``_target``). Close each open span on another
    branch and, if the session holds a branch, continue the turn there.

    Registered before each commit of a locked session, so every write that changes statuses
    (CLI, web, undo and redo) credits the rest of the turn to the right branch.
    """
    session.flush()
    ownership.sync_paths(session)
    connection = session.connection()
    moved = [
        (row.id, row.session_id, target)
        for row in connection.execute(
            sqlalchemy.select(_span.c.id, _span.c.session_id, _span.c.branch_id).where(
                _span.c.ended_at.is_(None)
            )
        )
        if row.branch_id != (target := _target(session, row.session_id))
    ]
    if not moved:
        return
    now = models.utc_now()
    connection.execute(
        sqlalchemy.update(_span)
        .where(_span.c.id.in_([span_id for span_id, _, _ in moved]))
        .values(ended_at=now)
    )
    opened = [
        {"branch_id": target, "session_id": session_id, "started_at": now}
        for _, session_id, target in moved
        if target is not None
    ]
    if opened:
        connection.execute(sqlalchemy.insert(_span), opened)


def worked(session: sqlalchemy.orm.Session, branch_id: int) -> datetime.timedelta:
    """Agent time on ``branch_id`` and every branch below it, pruned ones included.

    A turn not confirmed yet (running, or interrupted) counts until its last measurement
    (``progress``), nothing before one: time never grows by itself, even when a claim
    change closes a dead turn's span long after its last measurement.
    """
    connection = session.connection()
    last = (
        sqlalchemy.select(
            _span.c.session_id, sqlalchemy.func.max(_span.c.measured_until).label("at")
        )
        .where(~_span.c.confirmed)
        .group_by(_span.c.session_id)
        .subquery()
    )
    rows = connection.execute(
        sqlalchemy.select(
            _span.c.started_at, _span.c.ended_at, _span.c.confirmed, last.c.at
        )
        .outerjoin(last, last.c.session_id == _span.c.session_id)
        .where(_span.c.branch_id.in_(_subtree(connection, branch_id)))
    )
    total = datetime.timedelta()
    for row in rows:
        if row.confirmed:
            end = row.ended_at
        elif row.at is None:
            continue
        else:
            end = row.at if row.ended_at is None else min(row.ended_at, row.at)
        total += max(end - row.started_at, datetime.timedelta())
    return total


def output_tokens(session: sqlalchemy.orm.Session, branch_id: int) -> int:
    """Output tokens on ``branch_id`` and every branch below it, pruned ones included:
    a running turn's as measured so far, unmeasured spans count as 0."""
    connection = session.connection()
    total = connection.scalar(
        sqlalchemy.select(sqlalchemy.func.sum(_span.c.output_tokens)).where(
            _span.c.branch_id.in_(_subtree(connection, branch_id))
        )
    )
    return total or 0


def cost(session: sqlalchemy.orm.Session, branch_id: int) -> float:
    """API-equivalent dollars on ``branch_id`` and every branch below it, pruned ones
    included: a running turn's as measured so far, spans without a cost count as 0."""
    connection = session.connection()
    total = connection.scalar(
        sqlalchemy.select(sqlalchemy.func.sum(_span.c.cost)).where(
            _span.c.branch_id.in_(_subtree(connection, branch_id))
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
