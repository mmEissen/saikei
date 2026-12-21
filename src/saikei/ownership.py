"""Branches the user marked owned: the session linked to an owned branch changes the
branch and its descendants without asking (see ``proposals.draft_if_needed``)."""

import typing

import sqlalchemy
import sqlalchemy.orm

from saikei import errors, models

_branch = typing.cast("sqlalchemy.Table", models.Branch.__table__)


def owned_root(session: sqlalchemy.orm.Session, session_id: str) -> int | None:
    """The branch ``session_id`` is linked to, if it is owned and in the tree."""
    root = (
        session.connection()
        .execute(
            sqlalchemy.select(_branch.c.id).where(
                _branch.c.session_id == session_id, _branch.c.owned.is_(True)
            )
        )
        .scalar()
    )
    if root is None or root not in visible(session):
        return None
    return root


def scope(
    session: sqlalchemy.orm.Session, session_id: str, agent_id: str | None = None
) -> frozenset[int]:
    """The branches a holder of ``session_id`` changes without asking; empty without an
    owned branch. The main thread (``agent_id`` ``None``): the owned branch and its
    descendants in the tree, without the sub-trees its subagents hold. A subagent: the
    sub-tree it holds."""
    root = owned_root(session, session_id)
    if root is None:
        return frozenset()
    owned = _subtree(session, root)
    claims = _live_claims(session, session_id)
    if agent_id is not None:
        claimed = claims.get(agent_id)
        if claimed is None:
            return frozenset()
        return _subtree(session, claimed) & owned
    for claimed in claims.values():
        owned -= _subtree(session, claimed)
    return owned


def _subtree(session: sqlalchemy.orm.Session, root: int) -> frozenset[int]:
    """``root`` and its descendants, without pruned branches and what is below them."""
    children: dict[int, list[int]] = {}
    for branch_id, parent_id in session.connection().execute(
        sqlalchemy.select(_branch.c.id, _branch.c.parent_id).where(
            _branch.c.pruned_at.is_(None)
        )
    ):
        if parent_id is not None:
            children.setdefault(parent_id, []).append(branch_id)
    found = {root}
    pending = [root]
    while pending:
        for child in children.get(pending.pop(), []):
            found.add(child)
            pending.append(child)
    return frozenset(found)


_claim = typing.cast("sqlalchemy.Table", models.AgentClaim.__table__)


def _live_claims(session: sqlalchemy.orm.Session, session_id: str) -> dict[str, int]:
    """The branch each running subagent of ``session_id`` holds, by agent id. A claim on
    a branch that left the session's owned branch (pruned, moved out, or the branch went
    to another session) is dead."""
    root = owned_root(session, session_id)
    if root is None:
        return {}
    owned = _subtree(session, root)
    return {
        row.agent_id: row.branch_id
        for row in session.connection().execute(
            sqlalchemy.select(_claim.c.agent_id, _claim.c.branch_id).where(
                _claim.c.session_id == session_id, _claim.c.ended_at.is_(None)
            )
        )
        if row.branch_id in owned
    }


class HeldByAgentError(errors.RefusedError):
    def __init__(self, branch_id: int, agent_id: str) -> None:
        super().__init__(f"#{branch_id} is held by subagent {agent_id} until it stops")
        self.branch_id = branch_id
        self.agent_id = agent_id


class OwnedBranchClaimError(errors.RefusedError):
    def __init__(self, branch_id: int) -> None:
        super().__init__(
            f"#{branch_id} is the owned branch: a subagent takes a branch below it"
        )


def held_by(session: sqlalchemy.orm.Session, branch_id: int) -> tuple[str, str] | None:
    """The session and subagent whose running claim covers the branch, if any."""
    sessions = session.connection().execute(
        sqlalchemy.select(_claim.c.session_id)
        .where(_claim.c.ended_at.is_(None))
        .distinct()
    )
    for (session_id,) in sessions.all():
        for agent_id, claimed in _live_claims(session, session_id).items():
            if branch_id in _subtree(session, claimed):
                return session_id, agent_id
    return None


def end_claims(session: sqlalchemy.orm.Session, branch_id: int) -> None:
    """End every running claim on ``branch_id`` or below it."""
    below = _subtree(session, branch_id)
    session.connection().execute(
        sqlalchemy.update(_claim)
        .where(_claim.c.ended_at.is_(None), _claim.c.branch_id.in_(below))
        .values(ended_at=models.utc_now())
    )


def end_agent(session: sqlalchemy.orm.Session, session_id: str, agent_id: str) -> None:
    """The subagent stopped: the sub-tree it held goes back to the main thread."""
    session.connection().execute(
        sqlalchemy.update(_claim)
        .where(
            _claim.c.session_id == session_id,
            _claim.c.agent_id == agent_id,
            _claim.c.ended_at.is_(None),
        )
        .values(ended_at=models.utc_now())
    )


def owned_ancestor(session: sqlalchemy.orm.Session, branch_id: int) -> int | None:
    """The nearest owned ancestor of the branch: its session changes the branch without
    asking."""
    parent_id = (
        session.connection()
        .execute(
            sqlalchemy.select(_branch.c.parent_id).where(_branch.c.id == branch_id)
        )
        .scalar()
    )
    while parent_id is not None:
        row = (
            session.connection()
            .execute(
                sqlalchemy.select(_branch.c.parent_id, _branch.c.owned).where(
                    _branch.c.id == parent_id
                )
            )
            .one()
        )
        if row.owned:
            return parent_id
        parent_id = row.parent_id
    return None


def visible(session: sqlalchemy.orm.Session) -> set[int]:
    """Ids of the branches in the tree: not pruned and no pruned ancestor."""
    rows = {
        branch_id: (parent_id, pruned_at)
        for branch_id, parent_id, pruned_at in session.connection().execute(
            sqlalchemy.select(_branch.c.id, _branch.c.parent_id, _branch.c.pruned_at)
        )
    }
    known: dict[int, bool] = {}

    def is_visible(branch_id: int) -> bool:
        if branch_id not in known:
            parent_id, pruned_at = rows[branch_id]
            known[branch_id] = pruned_at is None and (
                parent_id is None or is_visible(parent_id)
            )
        return known[branch_id]

    return {branch_id for branch_id in rows if is_visible(branch_id)}


def owner_session(session: sqlalchemy.orm.Session, branch_id: int) -> str | None:
    """The session that works on the branch: its own, else that of its nearest owned
    ancestor."""
    own = (
        session.connection()
        .execute(
            sqlalchemy.select(_branch.c.session_id).where(_branch.c.id == branch_id)
        )
        .scalar()
    )
    if own is not None:
        return own
    root = owned_ancestor(session, branch_id)
    if root is None:
        return None
    return (
        session.connection()
        .execute(sqlalchemy.select(_branch.c.session_id).where(_branch.c.id == root))
        .scalar()
    )


_path = typing.cast("sqlalchemy.Table", models.PathChange.__table__)


class PathConflictError(errors.RefusedError):
    def __init__(self, current_id: int) -> None:
        super().__init__(f"one doing path: set #{current_id} done or todo first")
        self.current_id = current_id


def current(
    session: sqlalchemy.orm.Session, session_id: str, agent_id: str | None = None
) -> int | None:
    """The deepest branch on the doing path of a holder of ``session_id``: the branch it
    last set doing, while that is doing and in its scope, else its nearest ancestor that
    is, else its root (the owned branch, or the branch a subagent holds). ``None`` with an
    empty scope."""
    in_scope = scope(session, session_id, agent_id)
    if not in_scope:
        return None
    root = (
        _live_claims(session, session_id)[agent_id]
        if agent_id is not None
        else owned_root(session, session_id)
    )
    assert root is not None
    latest = _latest(session, session_id, agent_id, taken_only=True)
    if latest is None:
        return root
    rows = {
        row.id: (row.parent_id, row.status)
        for row in session.connection().execute(
            sqlalchemy.select(_branch.c.id, _branch.c.parent_id, _branch.c.status)
        )
    }
    branch_id: int | None = latest
    while branch_id is not None and branch_id != root and branch_id in rows:
        if branch_id in in_scope and rows[branch_id][1] == models.Status.DOING:
            return branch_id
        branch_id = rows[branch_id][0]
    return root


def _latest(
    session: sqlalchemy.orm.Session,
    session_id: str,
    agent_id: str | None,
    *,
    taken_only: bool = False,
) -> int | None:
    """The branch of the holder's latest ``path_change``, if any; with ``taken_only``,
    of the latest one the holder made by setting a branch doing."""
    holder = (
        _path.c.agent_id.is_(None) if agent_id is None else _path.c.agent_id == agent_id
    )
    taken = _path.c.taken.is_(True) if taken_only else sqlalchemy.true()
    return (
        session.connection()
        .execute(
            sqlalchemy.select(_path.c.branch_id)
            .where(_path.c.session_id == session_id, holder, taken)
            .order_by(_path.c.id.desc())
            .limit(1)
        )
        .scalar()
    )


def take_path(
    session: sqlalchemy.orm.Session,
    session_id: str,
    branch_id: int,
    agent_id: str | None = None,
) -> bool:
    """Make ``branch_id`` the current branch of a holder of ``session_id``: it must be the
    current branch or below it. ``False`` for an ancestor of the current branch, which
    stays current: nothing to do. A subagent that holds nothing yet takes the sub-tree of
    ``branch_id``, a branch below the owned branch in the main thread's scope.

    Raises
    ------
    PathConflictError
        The branch is on another path. Nothing is changed.
    HeldByAgentError
        Another subagent holds a branch below ``branch_id``. Nothing is changed.
    OwnedBranchClaimError
        A subagent tried to take the owned branch itself. Nothing is changed.
    """
    claims = _live_claims(session, session_id)
    if agent_id is not None and agent_id not in claims:
        if branch_id == owned_root(session, session_id):
            raise OwnedBranchClaimError(branch_id)
        below = _subtree(session, branch_id)
        for other, claimed in claims.items():
            if claimed in below:
                raise HeldByAgentError(claimed, other)
        now = models.utc_now()
        session.connection().execute(
            sqlalchemy.insert(_claim).values(
                session_id=session_id,
                agent_id=agent_id,
                branch_id=branch_id,
                started_at=now,
            )
        )
        session.connection().execute(
            sqlalchemy.insert(_path).values(
                session_id=session_id, agent_id=agent_id, branch_id=branch_id, at=now
            )
        )
        return True
    current_id = current(session, session_id, agent_id)
    assert current_id is not None
    parents: dict[int, int | None] = {
        row.id: row.parent_id
        for row in session.connection().execute(
            sqlalchemy.select(_branch.c.id, _branch.c.parent_id)
        )
    }
    if _below(parents, current_id, branch_id):
        session.connection().execute(
            sqlalchemy.insert(_path).values(
                session_id=session_id,
                agent_id=agent_id,
                branch_id=branch_id,
                at=models.utc_now(),
            )
        )
        return True
    if _below(parents, branch_id, current_id):
        return False
    raise PathConflictError(current_id)


def _below(
    parents: dict[int, int | None], ancestor: int, branch_id: int | None
) -> bool:
    """Whether ``branch_id`` is ``ancestor`` or one of its descendants."""
    while branch_id is not None:
        if branch_id == ancestor:
            return True
        branch_id = parents[branch_id]
    return False


def sync_paths(session: sqlalchemy.orm.Session) -> None:
    """Record the current branch of every holder whose current branch changed since its
    latest ``path_change`` (done, todo, prune, undo, redo): the main thread of each
    session with an owned branch and each of its running subagents."""
    connection = session.connection()
    owners = connection.execute(
        sqlalchemy.select(_branch.c.session_id).where(
            _branch.c.owned.is_(True), _branch.c.session_id.is_not(None)
        )
    ).scalars()
    holders = [
        (session_id, agent_id)
        for session_id in owners.all()
        for agent_id in [None, *_live_claims(session, session_id)]
    ]
    now = models.utc_now()
    for session_id, agent_id in holders:
        current_id = current(session, session_id, agent_id)
        if current_id is not None and current_id != _latest(
            session, session_id, agent_id
        ):
            connection.execute(
                sqlalchemy.insert(_path).values(
                    session_id=session_id,
                    agent_id=agent_id,
                    branch_id=current_id,
                    at=now,
                    taken=False,
                )
            )
