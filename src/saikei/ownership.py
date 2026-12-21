"""Branches the user marked owned: the session linked to an owned branch changes the
branch and its descendants without asking (see ``proposals.draft_if_needed``)."""

import typing

import sqlalchemy
import sqlalchemy.orm

from saikei import models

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


def scope(session: sqlalchemy.orm.Session, session_id: str) -> frozenset[int]:
    """The owned branch of ``session_id`` and its descendants in the tree; empty without
    one."""
    root = owned_root(session, session_id)
    if root is None:
        return frozenset()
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


class PathConflictError(Exception):
    def __init__(self, current_id: int) -> None:
        super().__init__(f"one doing path: set #{current_id} done or todo first")
        self.current_id = current_id


def current(session: sqlalchemy.orm.Session, session_id: str) -> int | None:
    """The deepest branch on the doing path of ``session_id`` in its owned branch: the
    branch it last set doing, while that is doing and in the scope, else its nearest
    ancestor that is, else the owned branch. ``None`` without an owned branch."""
    root = owned_root(session, session_id)
    if root is None:
        return None
    connection = session.connection()
    latest = connection.execute(
        sqlalchemy.select(_path.c.branch_id)
        .where(_path.c.session_id == session_id, _path.c.agent_id.is_(None))
        .order_by(_path.c.id.desc())
        .limit(1)
    ).scalar()
    if latest is None:
        return root
    rows = {
        row.id: (row.parent_id, row.status)
        for row in connection.execute(
            sqlalchemy.select(_branch.c.id, _branch.c.parent_id, _branch.c.status)
        )
    }
    in_scope = scope(session, session_id)
    branch_id: int | None = latest
    while branch_id is not None and branch_id != root:
        if branch_id in in_scope and rows[branch_id][1] == models.Status.DOING:
            return branch_id
        branch_id = rows[branch_id][0]
    return root


def take_path(session: sqlalchemy.orm.Session, session_id: str, branch_id: int) -> bool:
    """Make ``branch_id``, in the scope of ``session_id``, its current branch: it must be
    the current branch or below it. ``False`` for an ancestor of the current branch, which
    stays current: nothing to do.

    Raises
    ------
    PathConflictError
        The branch is on another path. Nothing is changed.
    """
    current_id = current(session, session_id)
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
                session_id=session_id, branch_id=branch_id, at=models.utc_now()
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
