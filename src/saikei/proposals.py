"""Tree changes the agent proposes and the user accepts or rejects in the web UI.

The agent's ask-first commands do not change the tree: ``propose`` checks the change with a
dry run and stores it, ``await_proposal`` waits for the user's answer. The web UI calls
``accept``, which applies the change as the user's only if the tree is still the one the
proposal was made on, or ``reject``.
"""

import collections.abc
import dataclasses
import hashlib
import os
import time
import typing

import sqlalchemy
import sqlalchemy.orm

from saikei import core, db, models

_table = typing.cast("sqlalchemy.Table", models.Proposal.__table__)
_branch = typing.cast("sqlalchemy.Table", models.Branch.__table__)


@dataclasses.dataclass(frozen=True)
class Operation:
    run: collections.abc.Callable[..., object]
    """Applies the change: ``run(engine, **arguments)``."""
    summary: collections.abc.Callable[[dict[str, object]], str]
    """The change in one line for the user, from the arguments."""
    output: collections.abc.Callable[[object], str] = lambda _result: ""
    """What the command prints once accepted, from ``run``'s result."""


def _move(engine: sqlalchemy.Engine, placement: str, **arguments: typing.Any) -> object:
    return core.move_branch(engine, placement=core.Placement(placement), **arguments)


def _set_status(
    engine: sqlalchemy.Engine, status: str, **arguments: typing.Any
) -> object:
    return core.set_status(engine, status=models.Status(status), **arguments)


def _move_summary(arguments: dict[str, object]) -> str:
    where = {
        "above": "above the row of",
        "below": "below the row of",
        "tie": "into the row of",
    }[str(arguments["placement"])]
    summary = f"Move #{arguments['branch_id']} {where} #{arguments['target_id']}"
    if arguments.get("with_descendants"):
        summary += " with sub-branches"
    return summary


def _summary_text(result: object) -> str:
    summary = getattr(result, "summary", "")
    return summary[:1].upper() + summary[1:] if summary else ""


OPERATIONS: dict[str, Operation] = {
    "create_branch": Operation(
        core.create_branch,
        lambda a: f'Add "{a["title"]}" under #{a["parent_id"]}',
        str,
    ),
    "move_branch": Operation(
        _move,
        _move_summary,
        lambda result: getattr(result, "message", None) or "",
    ),
    "reparent_branch": Operation(
        core.reparent_branch,
        lambda a: f"Move #{a['branch_id']} under #{a['parent_id']}",
    ),
    "prune_branch": Operation(core.prune_branch, lambda a: f"Prune #{a['branch_id']}"),
    "restore_branch": Operation(
        core.restore_branch,
        lambda a: f"Restore #{a['branch_id']} under #{a['parent_id']}",
    ),
    "set_status": Operation(
        _set_status,
        lambda a: f"Set #{a['branch_id']} to {a['status']}",
    ),
    "edit_title": Operation(
        core.edit_title, lambda a: f'Rename #{a["branch_id"]} to "{a["title"]}"'
    ),
    "edit_goal": Operation(
        core.edit_goal, lambda a: f"Set goal of #{a['branch_id']}: {a['goal']}"
    ),
    "edit_details": Operation(
        core.edit_details, lambda a: f"Replace details of #{a['branch_id']}"
    ),
}


class UnknownOperationError(ValueError):
    def __init__(self, operation: str) -> None:
        super().__init__(f"{operation!r} cannot be proposed")


class NotPendingError(Exception):
    """The proposal was already answered, or its command stopped waiting."""

    def __init__(self, proposal_id: int) -> None:
        super().__init__(f"proposal #{proposal_id} is no longer pending")


class ProposalWaitingError(Exception):
    """Another proposal still waits for the user's answer: one at a time."""

    def __init__(self, proposal_id: int) -> None:
        super().__init__(
            f"proposal #{proposal_id} is waiting for the user's answer; "
            "propose the next change once it is answered"
        )


class StaleError(Exception):
    """The tree changed since the proposal was made."""


def _operation(name: str) -> Operation:
    operation = OPERATIONS.get(name)
    if operation is None:
        raise UnknownOperationError(name)
    return operation


def fingerprint(session: sqlalchemy.orm.Session) -> str:
    """A hash of every branch row's tree columns: changes whenever the tree changes."""
    columns = (
        _branch.c.id,
        _branch.c.parent_id,
        _branch.c.title,
        _branch.c.goal,
        _branch.c.details,
        _branch.c.status,
        _branch.c.estimate,
        _branch.c.rank,
        _branch.c.pruned_at,
    )
    rows = session.connection().execute(
        sqlalchemy.select(*columns).order_by(_branch.c.id)
    )
    return hashlib.sha256(repr([tuple(row) for row in rows]).encode()).hexdigest()


def propose(
    engine: sqlalchemy.Engine, operation: str, arguments: dict[str, object]
) -> int:
    """Check the change with a dry run and store it as a pending proposal; return its id.

    A change that needs a confirmation token stores the token: accepting the proposal is
    the confirmation, and the token makes sure the change is still the one shown.

    Raises
    ------
    UnknownOperationError
        ``operation`` is not in ``OPERATIONS``.
    ProposalWaitingError
        Another proposal still waits for the user's answer. Nothing is stored.
    Exception
        Whatever the operation raises for an invalid change. Nothing is stored.
    """
    run = _operation(operation)
    arguments = dict(arguments)
    summary = run.summary(arguments)
    checked: list[str] = []

    def take_fingerprint(session: sqlalchemy.orm.Session) -> None:
        checked.append(fingerprint(session))

    # The fingerprint is of the tree the dry run checked (same lock), so a change in
    # between makes the proposal stale instead of applying to a tree nobody checked.
    try:
        with db.dry_run(), db.guarded(take_fingerprint, lambda _session: None):
            run.run(engine, **arguments)
    except db.DryRunCommit:
        pass
    except core.ConfirmationNeededError as needed:
        arguments["confirmed"] = needed.change.token
        summary = f"{summary}: {needed.change.summary}"
    except core.PruneConfirmationNeededError as needed:
        arguments["confirmed"] = needed.prune.token
        summary = _summary_text(needed.prune)
    except core.ReparentConfirmationNeededError as needed:
        arguments["confirmed"] = needed.reparent.token
        summary = _summary_text(needed.reparent)
    with db.locked_session(engine) as session:
        waiting = next(iter(_pending(session)), None)
        if waiting is not None:
            raise ProposalWaitingError(waiting.id)
        result = session.connection().execute(
            sqlalchemy.insert(_table).values(
                operation=operation,
                arguments=arguments,
                summary=summary,
                fingerprint=checked[0],
                status=models.ProposalStatus.PENDING,
                reason="",
                waiting_pid=os.getpid(),
                created_at=models.utc_now(),
            )
        )
        session.commit()
    (proposal_id,) = result.inserted_primary_key or (None,)
    assert isinstance(proposal_id, int)
    return proposal_id


def _get(session: sqlalchemy.orm.Session, proposal_id: int) -> models.Proposal:
    proposal = session.get(models.Proposal, proposal_id, populate_existing=True)
    if proposal is None:
        raise NotPendingError(proposal_id)
    return proposal


def _is_pending(proposal: models.Proposal) -> bool:
    return (
        proposal.status is models.ProposalStatus.PENDING
        and proposal.waiting_pid is not None
        and core.process_alive(proposal.waiting_pid)
    )


def _set(session: sqlalchemy.orm.Session, proposal_id: int, **values: object) -> None:
    session.connection().execute(
        sqlalchemy.update(_table).where(_table.c.id == proposal_id).values(**values)
    )


def _pending(session: sqlalchemy.orm.Session) -> list[models.Proposal]:
    proposals = session.scalars(
        sqlalchemy.select(models.Proposal)
        .where(models.Proposal.status == models.ProposalStatus.PENDING)
        .order_by(models.Proposal.id)
    ).all()
    return [proposal for proposal in proposals if _is_pending(proposal)]


def pending(engine: sqlalchemy.Engine) -> list[models.Proposal]:
    """Pending proposals whose command still waits, oldest first."""
    with sqlalchemy.orm.Session(engine) as session:
        proposals = _pending(session)
        session.expunge_all()
    return proposals


def accept(engine: sqlalchemy.Engine, proposal_id: int) -> models.ProposalStatus:
    """Apply the proposal through ``engine`` (the user's) if the tree is unchanged.

    The check and the change run under one write lock, and the proposal is marked accepted
    in the change's commit. A changed tree marks it stale and changes nothing.

    Raises
    ------
    NotPendingError
        Already answered, or its command stopped waiting. Nothing is changed.
    Exception
        An error of the operation (the tree is unchanged, so not expected): the proposal is
        marked stale and the error raised.
    """
    with sqlalchemy.orm.Session(engine) as session:
        proposal = _get(session, proposal_id)
        operation, arguments = proposal.operation, dict(proposal.arguments)
    run = _operation(operation)

    def check(session: sqlalchemy.orm.Session) -> None:
        proposal = _get(session, proposal_id)
        if not _is_pending(proposal):
            raise NotPendingError(proposal_id)
        if proposal.fingerprint != fingerprint(session):
            raise StaleError
        session.expunge(proposal)

    def mark_accepted(session: sqlalchemy.orm.Session) -> None:
        _set(session, proposal_id, status=models.ProposalStatus.ACCEPTED)

    try:
        with db.guarded(check, mark_accepted):
            result = run.run(engine, **arguments)
    except NotPendingError:
        raise
    except (
        StaleError,
        # The token no longer matches: the change is not the one shown.
        core.ConfirmationNeededError,
        core.PruneConfirmationNeededError,
        core.ReparentConfirmationNeededError,
    ):
        _finish(engine, proposal_id, models.ProposalStatus.STALE)
        return models.ProposalStatus.STALE
    except Exception:
        _finish(engine, proposal_id, models.ProposalStatus.STALE)
        raise
    output = ""
    try:
        output = run.output(result)
    finally:
        # Always written: the waiting command returns once it sees the output.
        _write_output(engine, proposal_id, output)
    return models.ProposalStatus.ACCEPTED


def _write_output(engine: sqlalchemy.Engine, proposal_id: int, output: str) -> None:
    """Mark accepted with ``output``; also marks a change that changed nothing (it has
    no commit, so ``mark_accepted`` never ran), unless the user rejected it meanwhile."""
    with db.locked_session(engine) as session:
        session.connection().execute(
            sqlalchemy.update(_table)
            .where(
                _table.c.id == proposal_id,
                _table.c.status.in_(
                    [models.ProposalStatus.PENDING, models.ProposalStatus.ACCEPTED]
                ),
            )
            .values(status=models.ProposalStatus.ACCEPTED, output=output)
        )
        session.commit()


def reject(engine: sqlalchemy.Engine, proposal_id: int, reason: str) -> None:
    """Mark the proposal rejected with ``reason`` (may be empty).

    Raises
    ------
    NotPendingError
        Already answered, or its command stopped waiting. Nothing is changed.
    """
    with db.locked_session(engine) as session:
        if not _is_pending(_get(session, proposal_id)):
            raise NotPendingError(proposal_id)
        _set(session, proposal_id, status=models.ProposalStatus.REJECTED, reason=reason)
        session.commit()


def _finish(
    engine: sqlalchemy.Engine, proposal_id: int, status: models.ProposalStatus
) -> None:
    """Move a still pending proposal to ``status``."""
    with db.locked_session(engine) as session:
        session.connection().execute(
            sqlalchemy.update(_table)
            .where(
                _table.c.id == proposal_id,
                _table.c.status == models.ProposalStatus.PENDING,
            )
            .values(status=status)
        )
        session.commit()


OUTPUT_GRACE_SECONDS = 5.0
"""How long ``await_proposal`` waits for the output of an accepted proposal."""


def await_proposal(
    engine: sqlalchemy.Engine,
    proposal_id: int,
    *,
    poll_seconds: float = 0.5,
    output_grace_seconds: float = OUTPUT_GRACE_SECONDS,
) -> models.Proposal:
    """Wait until the user answers the proposal; return it (detached).

    An accepted proposal is returned once its output is written, or with ``output``
    ``None`` when it is not written within ``output_grace_seconds`` (the web UI stopped
    between applying and writing it): the change is applied either way. Leaving while it
    is still pending (SIGTERM as ``SystemExit``, Ctrl-C) withdraws it. No timeout while
    pending.
    """
    accepted_at: float | None = None
    with engine.connect() as watcher:
        version = db.data_version(watcher)
        try:
            while True:
                with sqlalchemy.orm.Session(engine) as session:
                    proposal = _get(session, proposal_id)
                    session.expunge(proposal)
                if proposal.status is models.ProposalStatus.PENDING:
                    version = db.wait_for_commit(watcher, version, poll_seconds)
                    continue
                if (
                    proposal.status is not models.ProposalStatus.ACCEPTED
                    or proposal.output is not None
                ):
                    return proposal
                if accepted_at is None:
                    accepted_at = time.monotonic()
                remaining = accepted_at + output_grace_seconds - time.monotonic()
                if remaining <= 0:
                    return proposal
                version = db.wait_for_commit(
                    watcher, version, poll_seconds, timeout=remaining
                )
        finally:
            _finish(engine, proposal_id, models.ProposalStatus.WITHDRAWN)
