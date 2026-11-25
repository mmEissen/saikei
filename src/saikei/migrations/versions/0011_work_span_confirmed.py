"""work span confirmed

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-25 14:01:04.832949
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | collections.abc.Sequence[str] | None = "0010"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # Adds a column and changes no rows: the undo history stays. Spans recorded before
    # (development only, 0010 was never released) stay unconfirmed and do not count.
    with op.batch_alter_table("work_span", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "confirmed", sa.Boolean(), server_default=sa.text("0"), nullable=False
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("work_span", schema=None) as batch_op:
        batch_op.drop_column("confirmed")
