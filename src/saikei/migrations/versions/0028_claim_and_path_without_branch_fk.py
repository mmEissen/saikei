"""claim and path without branch fk

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-21 17:40:00.000000
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | collections.abc.Sequence[str] | None = "0027"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def _path_change(with_fk: bool) -> sa.Table:
    return sa.Table(
        "path_change",
        sa.MetaData(),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=True),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        *([sa.ForeignKeyConstraint(["branch_id"], ["branch.id"])] if with_fk else []),
        sa.PrimaryKeyConstraint("id"),
        sa.Index("ix_path_change_holder", "session_id", "agent_id", "id"),
        sqlite_autoincrement=True,
    )


def _agent_claim(with_fk: bool) -> sa.Table:
    return sa.Table(
        "agent_claim",
        sa.MetaData(),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        *([sa.ForeignKeyConstraint(["branch_id"], ["branch.id"])] if with_fk else []),
        sa.PrimaryKeyConstraint("id"),
        sa.Index("ix_agent_claim_holder", "session_id", "agent_id"),
        sqlite_autoincrement=True,
    )


def _recreate(with_fk: bool) -> None:
    for table in (_path_change(with_fk), _agent_claim(with_fk)):
        with op.batch_alter_table(table.name, copy_from=table, recreate="always"):
            pass


def upgrade() -> None:
    _recreate(with_fk=False)


def downgrade() -> None:
    _recreate(with_fk=True)
