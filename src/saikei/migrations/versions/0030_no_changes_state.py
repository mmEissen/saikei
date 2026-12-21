"""no changes-requested document state

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-22 01:00:00.000000

A design or plan sent back for changes waits for approval again. Clears the undo
history only if a row changed.
"""

import collections.abc

from alembic import op

revision: str = "0030"
down_revision: str | collections.abc.Sequence[str] | None = "0029"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    connection = op.get_bind()
    changed = 0
    for column in ("design_state", "plan_state"):
        changed += connection.exec_driver_sql(
            f"UPDATE branch SET {column} = 'waiting' WHERE {column} = 'changes'"
        ).rowcount
    if changed:
        connection.exec_driver_sql("DELETE FROM change")


def downgrade() -> None:
    pass
