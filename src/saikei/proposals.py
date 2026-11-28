"""Tree changes the agent proposes and the user accepts or rejects in the web UI.

The agent's ask-first commands do not change the tree: ``propose`` checks the change with a
dry run and stores it, ``await_proposal`` waits for the user's answer. The web UI calls
``accept``, which applies the change as the user's only if the tree is still the one the
proposal was made on, or ``reject``.
"""

import collections.abc
import dataclasses
import hashlib
import logging
import os
import typing

import sqlalchemy
import sqlalchemy.orm

from saikei import core, db, models

_logger = logging.getLogger(__name__)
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


@dataclasses.dataclass(frozen=True)
class Step:
    """One change of a proposal: an operation and its keyword arguments (JSON values)."""

    operation: str
    arguments: dict[str, object]

    def as_json(self) -> dict[str, object]:
        return {"operation": self.operation, "arguments": self.arguments}

    @classmethod
    def from_json(cls, value: dict[str, object]) -> Step:
        arguments = value["arguments"]
        assert isinstance(arguments, dict)
        return cls(str(value["operation"]), dict(arguments))  # pyright: ignore[reportUnknownArgumentType]


@dataclasses.dataclass(frozen=True)
class Replayed:
    step: Step
    """The step as run: with the confirmation token it needed."""
    summary: str
    output: str
    """What the command prints for it, e.g. the id of a new branch."""


class ReplayError(Exception):
    """Step ``index`` of a proposal failed with ``error``."""

    def __init__(self, index: int, error: Exception) -> None:
        super().__init__(f"change {index + 1} failed: {error}")
        self.index = index
        self.error = error


def _replay(
    engine: sqlalchemy.Engine,
    session: sqlalchemy.orm.Session,
    steps: collections.abc.Sequence[Step],
    *,
    new_tokens: bool,
) -> list[Replayed]:
    """Run ``steps`` in order inside ``session`` (a ``db.batch``), each in a savepoint.

    With ``new_tokens``, a step that needs a confirmation token gets the token of the tree
    as it is now (checking a proposal); without, the stored token must still match
    (accepting it).

    Raises
    ------
    ReplayError
        A step failed; its savepoint is rolled back, earlier steps stay in ``session``.
    """
    replayed: list[Replayed] = []
    for index, step in enumerate(steps):
        run = _operation(step.operation)
        arguments = dict(step.arguments)
        if new_tokens:
            arguments.pop("confirmed", None)
        summary = run.summary(arguments)
        savepoint = session.begin_nested()
        try:
            try:
                result = run.run(engine, **arguments)
            except _CONFIRMATIONS as needed:
                if not new_tokens:
                    raise
                savepoint.rollback()
                token, summary = _confirmation(needed, summary)
                arguments["confirmed"] = token
                savepoint = session.begin_nested()
                result = run.run(engine, **arguments)
        except Exception as error:
            if savepoint.is_active:
                savepoint.rollback()
            raise ReplayError(index, error) from error
        savepoint.commit()
        replayed.append(
            Replayed(Step(step.operation, arguments), summary, run.output(result))
        )
    return replayed


_CONFIRMATIONS = (
    core.ConfirmationNeededError,
    core.PruneConfirmationNeededError,
    core.ReparentConfirmationNeededError,
)


def _confirmation(needed: Exception, summary: str) -> tuple[str, str]:
    """The token a confirmation error asks for, and the summary that shows its effect."""
    if isinstance(needed, core.ConfirmationNeededError):
        return needed.change.token, f"{summary}: {needed.change.summary}"
    if isinstance(needed, core.PruneConfirmationNeededError):
        return needed.prune.token, _summary_text(needed.prune)
    assert isinstance(needed, core.ReparentConfirmationNeededError)
    return needed.reparent.token, _summary_text(needed.reparent)


@dataclasses.dataclass(frozen=True)
class Proposed:
    proposal_id: int
    output: str
    """What the command prints, from the check (e.g. the id the new branch will get)."""


def propose(
    engine: sqlalchemy.Engine, operation: str, arguments: dict[str, object]
) -> Proposed:
    """Check the change with a dry run and store it as a pending proposal.

    The check, the fingerprint and the insert run under one write lock, so the stored
    fingerprint is of the tree that was checked. A change that needs a confirmation token
    stores the token: accepting the proposal is the confirmation, and the token makes sure
    the change is still the one shown.

    Raises
    ------
    UnknownOperationError
        ``operation`` is not in ``OPERATIONS``.
    ProposalWaitingError
        Another proposal still waits for the user's answer. Nothing is stored.
    Exception
        Whatever the operation raises for an invalid change. Nothing is stored.
    """
    _operation(operation)
    with db.batch(engine, None) as session:
        waiting = next(iter(_pending(session)), None)
        if waiting is not None:
            raise ProposalWaitingError(waiting.id)
        tree = fingerprint(session)
        check = session.begin_nested()
        try:
            (replayed,) = _replay(
                engine, session, [Step(operation, dict(arguments))], new_tokens=True
            )
        except ReplayError as failed:
            raise failed.error from None
        finally:
            check.rollback()
        result = session.connection().execute(
            sqlalchemy.insert(_table).values(
                operations=[replayed.step.as_json()],
                summaries=[replayed.summary],
                fingerprint=tree,
                status=models.ProposalStatus.PENDING,
                reason="",
                waiting_pid=os.getpid(),
                created_at=models.utc_now(),
            )
        )
        session.commit()
    (proposal_id,) = result.inserted_primary_key or (None,)
    assert isinstance(proposal_id, int)
    return Proposed(proposal_id, replayed.output)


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
    """Apply every change of the proposal through ``engine`` (the user's) if the tree is
    unchanged: all or nothing, in one commit that is one undo step.

    A changed tree, or a change that fails, marks it stale and changes nothing.

    Raises
    ------
    NotPendingError
        Already answered, or its command stopped waiting. Nothing is changed.
    """
    try:
        with db.batch(engine, f"proposal #{proposal_id}") as session:
            proposal = _get(session, proposal_id)
            if not _is_pending(proposal):
                raise NotPendingError(proposal_id)
            if proposal.fingerprint != fingerprint(session):
                raise StaleError
            steps = [Step.from_json(step) for step in proposal.operations]
            session.expunge(proposal)
            _replay(engine, session, steps, new_tokens=False)
            _set(session, proposal_id, status=models.ProposalStatus.ACCEPTED)
            session.commit()
    except (StaleError, ReplayError) as error:
        _logger.info(
            "proposal #%s not applied: %s", proposal_id, error or "tree changed"
        )
        _finish(engine, proposal_id, models.ProposalStatus.STALE)
        return models.ProposalStatus.STALE
    return models.ProposalStatus.ACCEPTED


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


def await_proposal(
    engine: sqlalchemy.Engine, proposal_id: int, *, poll_seconds: float = 0.5
) -> models.Proposal:
    """Wait until the user answers the proposal; return it (detached).

    Leaving while it is still pending (SIGTERM as ``SystemExit``, Ctrl-C) withdraws it. No
    timeout.
    """
    with engine.connect() as watcher:
        version = db.data_version(watcher)
        try:
            while True:
                with sqlalchemy.orm.Session(engine) as session:
                    proposal = _get(session, proposal_id)
                    session.expunge(proposal)
                if proposal.status is not models.ProposalStatus.PENDING:
                    return proposal
                version = db.wait_for_commit(watcher, version, poll_seconds)
        finally:
            _finish(engine, proposal_id, models.ProposalStatus.WITHDRAWN)
