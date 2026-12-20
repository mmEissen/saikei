"""cursor awaiting

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-19 20:38:41.206714
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | collections.abc.Sequence[str] | None = "0022"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("session_cursor", schema=None) as batch_op:
        batch_op.add_column(sa.Column("awaiting_pid", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("design_seen", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("plan_seen", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("session_cursor", schema=None) as batch_op:
        batch_op.drop_column("plan_seen")
        batch_op.drop_column("design_seen")
        batch_op.drop_column("awaiting_pid")
