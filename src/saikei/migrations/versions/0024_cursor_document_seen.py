"""cursor document seen

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-20 18:17:07.816163
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | collections.abc.Sequence[str] | None = "0023"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("session_cursor", schema=None) as batch_op:
        batch_op.add_column(sa.Column("design_seen", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("plan_seen", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("session_cursor", schema=None) as batch_op:
        batch_op.drop_column("plan_seen")
        batch_op.drop_column("design_seen")
