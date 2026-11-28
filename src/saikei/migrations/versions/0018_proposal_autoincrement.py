"""proposal autoincrement

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-28 18:00:00
"""

import collections.abc

from alembic import op

revision: str = "0018"
down_revision: str | collections.abc.Sequence[str] | None = "0017"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # 0017's batch rebuild dropped AUTOINCREMENT (the batch does not reflect it), so a
    # discarded proposal's id could be handed out again. Rebuild with it; rows are copied
    # as they are, so the undo history stays.
    with op.batch_alter_table(
        "proposal", recreate="always", table_kwargs={"sqlite_autoincrement": True}
    ):
        pass


def downgrade() -> None:
    # 0017 left the table without AUTOINCREMENT; keeping it changes nothing for 0017.
    pass
