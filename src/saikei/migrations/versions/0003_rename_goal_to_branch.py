"""rename goal to branch

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-23 15:10:00.000000
"""

import collections.abc

from alembic import op

revision: str = "0003"
down_revision: str | collections.abc.Sequence[str] | None = "0002"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def _rename(old: str, new: str) -> None:
    # A RENAME rewrites the self-referencing foreign key only with legacy_alter_table off,
    # and some SQLite builds (e.g. Python's on macOS) default it to on.
    connection = op.get_bind()
    legacy = connection.exec_driver_sql("PRAGMA legacy_alter_table").scalar()
    connection.exec_driver_sql("PRAGMA legacy_alter_table=OFF")
    try:
        op.rename_table(old, new)
    finally:
        connection.exec_driver_sql(f"PRAGMA legacy_alter_table={int(bool(legacy))}")


def upgrade() -> None:
    _rename("goal", "branch")


def downgrade() -> None:
    _rename("branch", "goal")
