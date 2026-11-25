"""thread awaiting

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-25 12:00:04.055938
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | collections.abc.Sequence[str] | None = "0007"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # Adds a nullable column and changes no rows: the undo history stays.
    op.add_column("thread", sa.Column("awaiting_pid", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("thread") as batch_op:
        batch_op.drop_column("awaiting_pid")
