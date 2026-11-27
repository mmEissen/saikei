"""proposal

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-28 00:24:46.278122
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | collections.abc.Sequence[str] | None = "0015"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # A new table; no rows change, so the undo history stays.
    op.create_table(
        "proposal",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("operation", sa.String(), nullable=False),
        sa.Column("arguments", sa.JSON(), nullable=False),
        sa.Column("summary", sa.String(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "accepted",
                "rejected",
                "stale",
                "withdrawn",
                name="proposalstatus",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("output", sa.String(), nullable=True),
        sa.Column("waiting_pid", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
    )


def downgrade() -> None:
    op.drop_table("proposal")
