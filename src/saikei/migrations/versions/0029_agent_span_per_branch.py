"""agent span per branch

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-21 16:55:48.176937

A subagent gets one span per branch it worked on. Changes no branch rows: the undo
history stays. Downgrading merges each subagent's spans into its first one.
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | collections.abc.Sequence[str] | None = "0028"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None

_TOKENS = (
    "input_tokens",
    "cache_creation_tokens",
    "cache_read_tokens",
    "output_tokens",
    "cost",
)


def upgrade() -> None:
    with op.batch_alter_table("path_change", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("taken", sa.Boolean(), nullable=False, server_default=sa.true())
        )
    op.drop_index("ix_work_span_agent", table_name="work_span")
    op.create_index(
        "ix_work_span_agent",
        "work_span",
        ["session_id", "agent_id", "branch_id"],
        unique=True,
    )


def downgrade() -> None:
    with op.batch_alter_table("path_change", schema=None) as batch_op:
        batch_op.drop_column("taken")
    op.drop_index("ix_work_span_agent", table_name="work_span")
    sums = ", ".join(
        f"{column} = (SELECT sum(other.{column}) FROM work_span other"
        " WHERE other.session_id = work_span.session_id"
        " AND other.agent_id = work_span.agent_id)"
        for column in _TOKENS
    )
    first = (
        "SELECT min(id) FROM work_span WHERE agent_id IS NOT NULL"
        " GROUP BY session_id, agent_id"
    )
    op.execute(f"UPDATE work_span SET {sums} WHERE id IN ({first})")
    op.execute(
        f"DELETE FROM work_span WHERE agent_id IS NOT NULL AND id NOT IN ({first})"
    )
    op.create_index(
        "ix_work_span_agent", "work_span", ["session_id", "agent_id"], unique=True
    )
