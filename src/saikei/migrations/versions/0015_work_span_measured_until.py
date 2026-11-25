"""work span measured until

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-25 16:24:15.720122
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | collections.abc.Sequence[str] | None = "0014"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # Adds a column and changes no rows: the undo history stays.
    with op.batch_alter_table("work_span", schema=None) as batch_op:
        batch_op.add_column(sa.Column("measured_until", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("work_span", schema=None) as batch_op:
        batch_op.drop_column("measured_until")
