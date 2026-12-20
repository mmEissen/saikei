"""branch owned

Adds a column; changes no branch rows, so the undo history stays.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-20 19:15:40.855567
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | collections.abc.Sequence[str] | None = "0024"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "branch",
        sa.Column("owned", sa.Boolean(), server_default=sa.text("0"), nullable=False),
    )


def downgrade() -> None:
    with op.batch_alter_table("branch", schema=None) as batch_op:
        batch_op.drop_column("owned")
