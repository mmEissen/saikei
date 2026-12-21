"""agent claim

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-21 16:24:30.979183
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | collections.abc.Sequence[str] | None = "0026"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_claim",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["branch_id"], ["branch.id"]),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
    )
    with op.batch_alter_table("agent_claim", schema=None) as batch_op:
        batch_op.create_index(
            "ix_agent_claim_holder", ["session_id", "agent_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("agent_claim", schema=None) as batch_op:
        batch_op.drop_index("ix_agent_claim_holder")
    op.drop_table("agent_claim")
