"""branch details

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-25 09:59:04.170857
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | collections.abc.Sequence[str] | None = "0005"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # Adds a column and changes no rows: the undo history stays (older entries' images
    # lack ``details``; history compares and restores only the columns an image has).
    with op.batch_alter_table("branch") as batch_op:
        batch_op.add_column(
            sa.Column("details", sa.String(), server_default="", nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("branch") as batch_op:
        batch_op.drop_column("details")
