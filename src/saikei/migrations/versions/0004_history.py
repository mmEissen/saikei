"""history

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-24 17:41:41.153546
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | collections.abc.Sequence[str] | None = "0003"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def _rebuild_branch(*, autoincrement: bool) -> None:
    # A rebuild renames the copy into place; the self-referencing foreign key survives
    # only with legacy_alter_table off (see 0003).
    connection = op.get_bind()
    legacy = connection.exec_driver_sql("PRAGMA legacy_alter_table").scalar()
    connection.exec_driver_sql("PRAGMA legacy_alter_table=OFF")
    try:
        with op.batch_alter_table(
            "branch",
            recreate="always",
            table_kwargs={"sqlite_autoincrement": autoincrement},
        ):
            pass
    finally:
        connection.exec_driver_sql(f"PRAGMA legacy_alter_table={int(bool(legacy))}")


def upgrade() -> None:
    op.create_table(
        "change",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column(
            "actor",
            sa.Enum("user", "agent", name="actor", native_enum=False),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("undone", sa.Boolean(), nullable=False),
        sa.Column("rows", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
    )
    # Never hand out a branch id again after undo deletes its branch.
    _rebuild_branch(autoincrement=True)


def downgrade() -> None:
    _rebuild_branch(autoincrement=False)
    op.drop_table("change")
