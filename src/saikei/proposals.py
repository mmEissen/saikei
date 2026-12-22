"""Tree changes the agent proposes and the user accepts or rejects in the web UI.

The agent's ask-first commands do not change the tree: ``propose`` checks the change with a
dry run and stores it, ``await_proposal`` waits for the user's answer. The web UI calls
``accept``, which applies the change as the user's only if the tree is still the one the
proposal was made on, or ``reject``.
"""

import collections.abc
import contextlib
import dataclasses
import hashlib
import logging
import os
import typing

import sqlalchemy
import sqlalchemy.orm

from saikei import core, db, errors, layout, models, ownership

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
    result_summary: (
        collections.abc.Callable[[dict[str, object], object], str] | None
    ) = None
    """Replaces ``summary`` once the change ran, from the arguments and ``run``'s result."""


def _move(
    engine: sqlalchemy.Engine,
    branch_id: int,
    placement: str,
    target_id: int,
    with_descendants: bool = False,
) -> core.MoveResult:
    return core.move_branches(
        engine,
        [branch_id],
        core.Placement(placement),
        target_id,
        with_descendants=with_descendants,
    )


def _reparent(
    engine: sqlalchemy.Engine,
    branch_id: int,
    parent_id: int,
    confirmed: str | None = None,
    with_descendants: bool = False,
) -> core.Reparent:
    return core.reparent_branches(
        engine,
        [branch_id],
        parent_id,
        confirmed=confirmed,
        with_descendants=with_descendants,
    )


def _set_status(
    engine: sqlalchemy.Engine,
    branch_id: int,
    status: str,
    confirmed: str | None = None,
    session_id: str | None = None,
    agent_id: str | None = None,
) -> core.StatusChange:
    return core.set_status(
        engine,
        branch_id,
        models.Status(status),
        confirmed=confirmed,
        session_id=session_id,
        agent_id=agent_id,
    )


def _edit_estimate(
    engine: sqlalchemy.Engine, branch_id: int, size: str | None
) -> object:
    return core.edit_estimate(engine, branch_id, models.Size(size) if size else None)


def _estimate_summary(arguments: dict[str, object]) -> str:
    size = arguments.get("size")
    if not size:
        return f"Clear estimate of #{arguments['branch_id']}"
    return (
        f"Set estimate of #{arguments['branch_id']} to {models.Size(str(size)).label}"
    )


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
    return core.capitalized(getattr(result, "summary", ""))


OPERATIONS: dict[str, Operation] = {
    "create_branch": Operation(
        core.create_branch,
        lambda a: f'Add "{a["title"]}" under #{a["parent_id"]}',
        str,
        lambda a, result: f"Add #{result} under #{a['parent_id']}",
    ),
    "move_branch": Operation(
        _move,
        _move_summary,
        lambda result: getattr(result, "message", None) or "",
    ),
    "reparent_branch": Operation(
        _reparent,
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
        core.edit_details,
        lambda a: (
            f"Add to details of #{a['branch_id']}"
            if a.get("append")
            else f"Replace details of #{a['branch_id']}"
        ),
    ),
    "edit_estimate": Operation(_edit_estimate, _estimate_summary),
    "attach_document": Operation(
        core.attach_document,
        lambda a: f"Attach {a['document']} of #{a['branch_id']}: {a['path']}",
    ),
}

_ASK_FIRST = frozenset(
    {
        "create_branch",
        "move_branch",
        "reparent_branch",
        "prune_branch",
        "restore_branch",
        "edit_title",
        "edit_goal",
    }
)


def asks_first(step: Step) -> bool:
    """Whether the change needs the user's OK, so it opens a draft (the others apply at
    once unless a draft is open)."""
    if step.operation == "set_status":
        return step.arguments.get("status") == models.Status.TODO.value
    if step.operation == "edit_details":
        return not step.arguments.get("append")
    return step.operation in _ASK_FIRST


class UnknownOperationError(ValueError):
    def __init__(self, operation: str) -> None:
        super().__init__(f"{operation!r} cannot be proposed")


class NotPendingError(errors.RefusedError):
    """The proposal was already answered, or its command stopped waiting."""

    def __init__(self, proposal_id: int) -> None:
        super().__init__(f"proposal #{proposal_id} is no longer pending")


class ProposalWaitingError(errors.RefusedError):
    """Another proposal still waits for the user's answer: one at a time."""

    def __init__(self, proposal_id: int) -> None:
        super().__init__(
            f"proposal #{proposal_id} is waiting for the user's answer; "
            "propose the next change once it is answered"
        )


class NoDraftError(errors.RefusedError):
    def __init__(self) -> None:
        super().__init__("there is no draft proposal")


class DraftBrokenError(errors.RefusedError):
    """A change already in the draft no longer works on the tree."""

    def __init__(self, index: int, error: Exception) -> None:
        super().__init__(
            f"the draft no longer works: change {index + 1} fails: {error}; "
            "run bonsai discard to drop the draft"
        )
        self.index = index
        self.error = error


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
    connection = session.connection()
    rows = [
        tuple(row)
        for row in connection.execute(
            sqlalchemy.select(*columns).order_by(_branch.c.id)
        )
    ]
    # The next branch id: ids printed while drafting must be the ids accept creates.
    next_id = connection.exec_driver_sql(
        "SELECT seq FROM sqlite_sequence WHERE name = 'branch'"
    ).scalar()
    return hashlib.sha256(repr((rows, next_id)).encode()).hexdigest()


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
            except core.ConfirmationNeededError as needed:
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
        if run.result_summary is not None:
            summary = run.result_summary(arguments, result)
        replayed.append(
            Replayed(Step(step.operation, arguments), summary, run.output(result))
        )
    return replayed


def _confirmation(
    needed: core.ConfirmationNeededError, summary: str
) -> tuple[str, str]:
    """The token a confirmation error asks for, and the summary that shows its effect."""
    if isinstance(needed, core.StatusConfirmationNeededError):
        return needed.change.token, f"{summary}: {needed.change.summary}"
    return needed.change.token, _summary_text(needed.change)


def _get(session: sqlalchemy.orm.Session, proposal_id: int) -> models.Proposal:
    proposal = session.get(models.Proposal, proposal_id, populate_existing=True)
    if proposal is None:
        raise NotPendingError(proposal_id)
    return proposal


def _is_pending(proposal: models.Proposal) -> bool:
    return (
        proposal.status is models.ProposalStatus.PENDING
        and proposal.waiting_pid is not None
        and db.process_alive(proposal.waiting_pid)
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

    Leaving while it is still pending (SIGTERM as ``SystemExit``, Ctrl-C) takes it back
    into the draft, so its changes are not lost (withdrawn if another draft was opened
    meanwhile). No timeout.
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
            _back_to_draft(engine, proposal_id)


def _back_to_draft(engine: sqlalchemy.Engine, proposal_id: int) -> None:
    """Make a still pending proposal the draft again, or withdraw it if there is one."""
    with db.locked_session(engine) as session:
        status = (
            models.ProposalStatus.WITHDRAWN
            if _current_draft(session) is not None
            else models.ProposalStatus.DRAFT
        )
        session.connection().execute(
            sqlalchemy.update(_table)
            .where(
                _table.c.id == proposal_id,
                _table.c.status == models.ProposalStatus.PENDING,
            )
            .values(status=status, waiting_pid=None)
        )
        session.commit()


@dataclasses.dataclass(frozen=True)
class Drafted:
    proposal_id: int
    opened: bool
    """This change opened the draft."""
    output: str
    """What the command prints for the change, e.g. the id the new branch will get."""
    changes: int
    """How many changes the draft holds now."""


def _current_draft(session: sqlalchemy.orm.Session) -> models.Proposal | None:
    return session.scalars(
        sqlalchemy.select(models.Proposal).where(
            models.Proposal.status == models.ProposalStatus.DRAFT
        )
    ).one_or_none()


def _refuse_while_waiting(session: sqlalchemy.orm.Session) -> None:
    waiting = next(iter(_pending(session)), None)
    if waiting is not None:
        raise ProposalWaitingError(waiting.id)


def _check(
    engine: sqlalchemy.Engine,
    session: sqlalchemy.orm.Session,
    steps: list[Step],
) -> list[Replayed]:
    """Replay ``steps`` and roll them back; tokens are taken from the tree as it is."""
    check = session.begin_nested()
    try:
        return _replay(engine, session, steps, new_tokens=True)
    finally:
        check.rollback()


@dataclasses.dataclass(frozen=True)
class Applied:
    """A change applied at once: inside the holder's owned branch, or one that needs no
    OK while no draft is open."""

    output: str
    """What the command prints for the change, e.g. the id of the new branch."""


def covers(scope: frozenset[int], root: int, step: Step) -> bool:
    """Whether ``step`` changes only branches of ``scope``, the owned branch ``root`` and
    its descendants, as far as its arguments tell (``_outside_kept`` checks the rest)."""
    arguments = step.arguments

    def inside(name: str) -> bool:
        return arguments.get(name) in scope

    def descendant() -> bool:
        return inside("branch_id") and arguments["branch_id"] != root

    match step.operation:
        case "create_branch":
            return inside("parent_id")
        case "prune_branch":
            return descendant()
        case "restore_branch":
            return inside("parent_id")
        case "edit_title" | "edit_goal":
            return descendant()
        case "set_status":
            return (
                arguments.get("status")
                in (models.Status.TODO.value, models.Status.DOING.value)
                and descendant()
            )
        case "edit_details" | "edit_estimate":
            return inside("branch_id")
        case "move_branch":
            return inside("branch_id") and inside("target_id")
        case "reparent_branch":
            return inside("branch_id") and inside("parent_id")
        case _:
            return False


def _snapshot(
    session: sqlalchemy.orm.Session,
) -> tuple[dict[int, tuple[object, ...]], dict[int, int]]:
    """Each branch's fields, and the rank of each branch in the tree."""
    rows = {
        row.id: tuple(row)[1:]
        for row in session.connection().execute(
            sqlalchemy.select(
                _branch.c.id,
                _branch.c.parent_id,
                _branch.c.title,
                _branch.c.goal,
                _branch.c.details,
                _branch.c.status,
                _branch.c.estimate,
                _branch.c.pruned_at,
                _branch.c.rank,
            )
        )
    }
    shown = ownership.visible(session)
    return {i: row[:-1] for i, row in rows.items()}, {
        i: typing.cast("int", row[-1]) for i, row in rows.items() if i in shown
    }


def _outside_kept(
    before: tuple[dict[int, tuple[object, ...]], dict[int, int]],
    after: tuple[dict[int, tuple[object, ...]], dict[int, int]],
    scope: frozenset[int],
) -> bool:
    """Whether every branch outside ``scope`` (before or after) kept its fields and its
    order, and every branch of the scope kept the outside branches above and beside it."""
    (fields_before, ranks_before), (fields_after, ranks_after) = before, after
    outside = (fields_before.keys() | fields_after.keys()) - scope
    if any(fields_before.get(i) != fields_after.get(i) for i in outside):
        return False

    def order(ranks: dict[int, int]) -> list[int]:
        return sorted((i for i in ranks if i in outside), key=lambda i: (ranks[i], i))

    if order(ranks_before) != order(ranks_after):
        return False

    def around(ranks: dict[int, int], branch_id: int) -> tuple[set[int], set[int]]:
        rank = ranks[branch_id]
        others = [i for i in ranks if i in outside]
        return {i for i in others if ranks[i] < rank}, {
            i for i in others if ranks[i] == rank
        }

    kept = scope & ranks_before.keys() & ranks_after.keys()
    return all(around(ranks_before, i) == around(ranks_after, i) for i in kept)


def _takes_claim(step: Step) -> bool:
    """Whether ``step`` is a subagent setting a branch doing: its first one takes the
    sub-tree (``ownership.take_path``)."""
    return (
        step.operation == "set_status"
        and step.arguments.get("status") == models.Status.DOING.value
    )


def _apply_owned(
    engine: sqlalchemy.Engine, step: Step, session_id: str, agent_id: str | None
) -> Applied | None:
    """Apply ``step`` at once if the holder (``session_id``, and ``agent_id`` for a
    subagent) owns what it changes and nothing outside its scope changes; ``None``
    otherwise, with nothing changed."""
    summary = _operation(step.operation).summary(step.arguments)
    label = summary[:1].lower() + summary[1:]
    with db.batch(engine, label) as session:
        root = ownership.owned_root(session, session_id)
        if root is None:
            return None
        scope = ownership.scope(session, session_id, agent_id)
        if agent_id is not None and not scope and _takes_claim(step):
            scope = ownership.scope(session, session_id)
        if not covers(scope, root, step):
            return None
        before = _snapshot(session)
        try:
            [replayed] = _replay(engine, session, [step], new_tokens=True)
        except ReplayError as failed:
            raise failed.error from None
        after = _snapshot(session)
        if not _outside_kept(
            before, after, scope | ownership.scope(session, session_id, agent_id)
        ):
            session.rollback()
            return None
        session.commit()
    return Applied(replayed.output)


def draft_if_needed(
    engine: sqlalchemy.Engine,
    step: Step,
    session_id: str | None = None,
    agent_id: str | None = None,
) -> Drafted | Applied:
    """Add the change to the draft proposal, opening one if the change asks first or has
    side effects that need a confirmation token.

    A change of ``session_id`` inside its owned branch (with ``agent_id``: inside the
    sub-tree that subagent holds, see ``ownership.scope``) applies at once instead when
    it changes nothing outside that scope (``Applied``), also while a draft is open or a
    proposal waits. A drafted change keeps no ``agent_id``: the subagent may be gone when
    the user accepts it.

    When no draft is open and the change does neither, it applies at once (``Applied``).
    Before it is added, the whole draft and the change are checked together on the
    current tree.

    Raises
    ------
    ProposalWaitingError
        A committed proposal waits for the user's answer.
    DraftBrokenError
        A change already in the draft fails now. The draft stays as it was.
    Exception
        The new change is invalid (the operation's error). The draft stays as it was.
    """
    operation = _operation(step.operation)
    if session_id is not None:
        applied = _apply_owned(engine, step, session_id, agent_id)
        if applied is not None:
            return applied
    direct = step
    step = Step(
        step.operation, {k: v for k, v in step.arguments.items() if k != "agent_id"}
    )
    with db.batch(engine, None) as session:
        _refuse_while_waiting(session)
        draft = _current_draft(session)
        steps = [] if draft is None else [Step.from_json(s) for s in draft.operations]
        tree = fingerprint(session)
        try:
            replayed = _check(engine, session, [*steps, step])
        except ReplayError as failed:
            if failed.index == len(steps):
                raise failed.error from None
            raise DraftBrokenError(failed.index, failed.error) from failed
        if (
            draft is None
            and not asks_first(step)
            and "confirmed" not in replayed[-1].step.arguments
        ):
            session.rollback()
            proposal_id = None
        else:
            values = {
                "operations": [r.step.as_json() for r in replayed],
                "summaries": [r.summary for r in replayed],
                "fingerprint": tree,
            }
            if draft is None:
                result = session.connection().execute(
                    sqlalchemy.insert(_table).values(
                        **values,
                        status=models.ProposalStatus.DRAFT,
                        reason="",
                        created_at=models.utc_now(),
                    )
                )
                (proposal_id,) = result.inserted_primary_key or (None,)
                assert isinstance(proposal_id, int)
            else:
                proposal_id = draft.id
                _set(session, proposal_id, **values)
            session.commit()
    if proposal_id is None:
        return Applied(operation.output(operation.run(engine, **direct.arguments)))
    return Drafted(proposal_id, draft is None, replayed[-1].output, len(replayed))


def commit(engine: sqlalchemy.Engine) -> int:
    """Send the draft to the user: check it on the current tree, store its fingerprint and
    make it pending, waited for by this process. Returns its id.

    Raises
    ------
    ProposalWaitingError, NoDraftError
        Nothing is changed.
    DraftBrokenError
        A change in the draft fails now. The draft stays as it was.
    """
    with db.batch(engine, None) as session:
        _refuse_while_waiting(session)
        draft = _current_draft(session)
        if draft is None:
            raise NoDraftError
        tree = fingerprint(session)
        steps = [Step.from_json(s) for s in draft.operations]
        try:
            replayed = _check(engine, session, steps)
        except ReplayError as failed:
            raise DraftBrokenError(failed.index, failed.error) from failed
        _set(
            session,
            draft.id,
            operations=[r.step.as_json() for r in replayed],
            summaries=[r.summary for r in replayed],
            fingerprint=tree,
            status=models.ProposalStatus.PENDING,
            waiting_pid=os.getpid(),
        )
        session.commit()
        return draft.id


def discard(engine: sqlalchemy.Engine) -> int:
    """Drop the draft; return how many changes it held.

    Raises
    ------
    NoDraftError
    """
    with db.locked_session(engine) as session:
        draft = _current_draft(session)
        if draft is None:
            raise NoDraftError
        count = len(draft.operations)
        session.connection().execute(
            sqlalchemy.delete(_table).where(_table.c.id == draft.id)
        )
        session.commit()
    return count


def _tree_rows(session: sqlalchemy.orm.Session) -> dict[int, tuple[object, ...]]:
    """Each branch's parent and the columns whose change marks it changed."""
    rows = session.connection().execute(
        sqlalchemy.select(
            _branch.c.id,
            _branch.c.parent_id,
            _branch.c.title,
            _branch.c.goal,
            _branch.c.details,
            _branch.c.status,
            _branch.c.estimate,
        )
    )
    return {row.id: tuple(row)[1:] for row in rows}


@contextlib.contextmanager
def _rolled_back(
    engine: sqlalchemy.Engine, proposal: models.Proposal
) -> collections.abc.Generator[sqlalchemy.orm.Session | None]:
    """A session on the tree ``proposal`` was made on, rolled back on exit; ``None`` if
    the tree changed since."""
    with db.batch(engine, None) as session:
        try:
            yield session if proposal.fingerprint == fingerprint(session) else None
        finally:
            session.rollback()


def _replay_proposal(
    engine: sqlalchemy.Engine,
    session: sqlalchemy.orm.Session,
    proposal: models.Proposal,
) -> bool:
    """Apply ``proposal`` in ``session``; ``False`` if a change fails or is not known to
    this version."""
    steps = [Step.from_json(step) for step in proposal.operations]
    try:
        _replay(engine, session, steps, new_tokens=False)
    except (ReplayError, UnknownOperationError) as error:
        _logger.info("proposal #%s has no preview: %s", proposal.id, error)
        return False
    session.expire_all()
    return True


def preview(
    engine: sqlalchemy.Engine, proposal: models.Proposal
) -> list[layout.Node] | None:
    """The tree as it would be after accepting ``proposal``, each branch marked with how
    the proposal changes it; pruned branches stay at their place. Changes nothing.

    ``None`` if the tree changed since the proposal was made, or a change fails on it or
    is not known to this version.
    """
    steps = [Step.from_json(step) for step in proposal.operations]
    moved_by_rank = {
        step.arguments["branch_id"] for step in steps if step.operation == "move_branch"
    }
    with _rolled_back(engine, proposal) as session:
        if session is None:
            return None
        visible_before = {node.id for node in core.layout_nodes(session)}
        before = _tree_rows(session)
        if not _replay_proposal(engine, session, proposal):
            return None
        after = _tree_rows(session)
        pruned = visible_before - {node.id for node in core.layout_nodes(session)}
        nodes = core.layout_nodes(session, include=pruned)

    def mark(branch_id: int) -> layout.Mark | None:
        if branch_id in pruned:
            return layout.Mark.PRUNED
        if branch_id not in visible_before:
            return layout.Mark.NEW
        if before[branch_id][0] != after[branch_id][0] or branch_id in moved_by_rank:
            return layout.Mark.MOVED
        if before[branch_id] != after[branch_id]:
            return layout.Mark.CHANGED
        return None

    return [dataclasses.replace(node, mark=mark(node.id)) for node in nodes]


def preview_branch(
    engine: sqlalchemy.Engine, proposal: models.Proposal, branch_id: int
) -> core.BranchDetails | None:
    """Branch ``branch_id`` as it would be after accepting ``proposal``. Changes nothing.

    ``None`` if ``proposal`` has no preview (see ``preview``) or the branch is not in
    the preview tree.
    """
    with _rolled_back(engine, proposal) as session:
        if session is None:
            return None
        visible_before = {node.id for node in core.layout_nodes(session)}
        if not _replay_proposal(engine, session, proposal):
            return None
        shown = core.layout_nodes(session, include=visible_before)
        if branch_id not in {node.id for node in shown}:
            return None
        return core.branch_details(session, branch_id)
