"""work span

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-25 13:50:43.477231
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | collections.abc.Sequence[str] | None = "0009"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # Adds a table and changes no rows: the undo history stays.
    op.create_table(
        "work_span",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["branch_id"],
            ["branch.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
    )


def downgrade() -> None:
    op.drop_table("work_span")
