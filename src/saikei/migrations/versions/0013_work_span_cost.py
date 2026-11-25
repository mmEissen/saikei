"""work span cost

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-25 15:14:00.706410
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | collections.abc.Sequence[str] | None = "0012"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # Adds a column and changes no rows: the undo history stays. Spans recorded before keep
    # a null cost (not measured).
    with op.batch_alter_table("work_span", schema=None) as batch_op:
        batch_op.add_column(sa.Column("cost", sa.Double(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("work_span", schema=None) as batch_op:
        batch_op.drop_column("cost")
