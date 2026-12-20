"""branch documents

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-19 20:34:00.593069
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | collections.abc.Sequence[str] | None = "0021"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("branch", schema=None) as batch_op:
        batch_op.add_column(sa.Column("design_path", sa.String(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "design_state",
                sa.Enum(
                    "waiting",
                    "approved",
                    "changes",
                    name="documentstate",
                    native_enum=False,
                ),
                nullable=True,
            )
        )
        batch_op.add_column(sa.Column("plan_path", sa.String(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "plan_state",
                sa.Enum(
                    "waiting",
                    "approved",
                    "changes",
                    name="documentstate",
                    native_enum=False,
                ),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "plan_build",
                sa.Enum("inline", "subagents", name="buildmode", native_enum=False),
                nullable=True,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("branch", schema=None) as batch_op:
        batch_op.drop_column("plan_build")
        batch_op.drop_column("plan_state")
        batch_op.drop_column("plan_path")
        batch_op.drop_column("design_state")
        batch_op.drop_column("design_path")
