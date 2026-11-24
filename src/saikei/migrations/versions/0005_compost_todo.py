"""compost holds only to-do branches

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-24 20:00:00.000000
"""

import collections.abc

from alembic import op

revision: str = "0005"
down_revision: str | collections.abc.Sequence[str] | None = "0004"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # Pruning now refuses done branches and sets doing ones to to-do; older projects may
    # hold pruned doing or done branches. Set every branch in a pruned subtree to to-do.
    connection = op.get_bind()
    connection.exec_driver_sql(
        """
        WITH RECURSIVE compost(id) AS (
            SELECT id FROM branch WHERE pruned_at IS NOT NULL
            UNION
            SELECT branch.id FROM branch JOIN compost ON branch.parent_id = compost.id
        )
        UPDATE branch SET status = 'todo'
        WHERE status != 'todo' AND id IN (SELECT id FROM compost)
        """
    )
    # rowcount is not reliable for an UPDATE with a CTE; changes() is.
    if connection.exec_driver_sql("SELECT changes()").scalar():
        # The undo history holds the old statuses; replaying it would fail.
        connection.exec_driver_sql("DELETE FROM change")
    else:
        # Undo only goes back to states that existed, but a redo could replay an old prune
        # of a subtree with done or doing branches into the compost.
        connection.exec_driver_sql("DELETE FROM change WHERE undone")


def downgrade() -> None:
    # Data only: the old statuses are gone, and to-do is valid for the old schema.
    pass
