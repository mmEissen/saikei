"""work span agent

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-25 15:44:33.537889
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | collections.abc.Sequence[str] | None = "0013"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # Adds a column and changes no rows: the undo history stays. Existing spans are turn
    # spans (null agent_id); null agent ids never collide in the unique index.
    with op.batch_alter_table("work_span", schema=None) as batch_op:
        batch_op.add_column(sa.Column("agent_id", sa.String(), nullable=True))
        batch_op.create_index(
            "ix_work_span_agent", ["session_id", "agent_id"], unique=True
        )


def downgrade() -> None:
    with op.batch_alter_table("work_span", schema=None) as batch_op:
        batch_op.drop_index("ix_work_span_agent")
        batch_op.drop_column("agent_id")
