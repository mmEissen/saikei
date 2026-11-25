"""work span tokens

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-25 14:41:25.697834
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | collections.abc.Sequence[str] | None = "0011"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None

_COLUMNS = (
    "input_tokens",
    "cache_creation_tokens",
    "cache_read_tokens",
    "output_tokens",
)


def upgrade() -> None:
    # Adds columns and changes no rows: the undo history stays. Spans recorded before keep
    # null counts (not measured).
    with op.batch_alter_table("work_span", schema=None) as batch_op:
        for name in _COLUMNS:
            batch_op.add_column(sa.Column(name, sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("work_span", schema=None) as batch_op:
        for name in reversed(_COLUMNS):
            batch_op.drop_column(name)
