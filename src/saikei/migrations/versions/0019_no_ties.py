"""every branch has its own rank

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-18 12:00:00.000000
"""

import collections.abc

from alembic import op

revision: str = "0019"
down_revision: str | collections.abc.Sequence[str] | None = "0018"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql(
        """
        UPDATE branch SET rank = (
            SELECT n FROM (
                SELECT id, ROW_NUMBER() OVER (ORDER BY rank, id) - 1 AS n FROM branch
            ) AS numbered
            WHERE numbered.id = branch.id
        )
        """
    )
    connection.exec_driver_sql("DELETE FROM change")


def downgrade() -> None:
    pass
