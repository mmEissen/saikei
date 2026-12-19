"""branch session

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-19 13:36:50.062072
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | collections.abc.Sequence[str] | None = "0019"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # Adds a column and changes no rows: the undo history stays.
    with op.batch_alter_table("branch", schema=None) as batch_op:
        batch_op.add_column(sa.Column("session_id", sa.String(), nullable=True))
        batch_op.create_index("ix_branch_session_id", ["session_id"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("branch", schema=None) as batch_op:
        batch_op.drop_index("ix_branch_session_id")
        batch_op.drop_column("session_id")
