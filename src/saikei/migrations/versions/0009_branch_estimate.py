"""branch estimate

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-25 12:49:01.708369
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | collections.abc.Sequence[str] | None = "0008"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # Adds a column and changes no rows: the undo history stays (older entries' images
    # lack ``estimate``; history compares and restores only the columns an image has).
    with op.batch_alter_table("branch") as batch_op:
        batch_op.add_column(
            sa.Column(
                "estimate",
                sa.Enum("xs", "s", "m", "l", "xl", name="size", native_enum=False),
                nullable=True,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("branch") as batch_op:
        batch_op.drop_column("estimate")
