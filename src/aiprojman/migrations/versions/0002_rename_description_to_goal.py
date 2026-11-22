"""rename description to goal

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-22 19:42:00.691757
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | collections.abc.Sequence[str] | None = "0001"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # A rename keeps the text; autogenerate would drop and re-add the column.
    with op.batch_alter_table("goal") as batch_op:
        batch_op.alter_column(
            "description", new_column_name="goal", existing_type=sa.String()
        )


def downgrade() -> None:
    with op.batch_alter_table("goal") as batch_op:
        batch_op.alter_column(
            "goal", new_column_name="description", existing_type=sa.String()
        )
