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
