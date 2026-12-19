"""session cursor

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-19 14:46:27.392548
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | collections.abc.Sequence[str] | None = "0020"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "session_cursor",
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("change_id", sa.Integer(), nullable=False),
        sa.Column("comment_id", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("session_id"),
    )


def downgrade() -> None:
    op.drop_table("session_cursor")
