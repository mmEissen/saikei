"""document seen per branch, path change

Adds tables and moves the seen document states from ``session_cursor`` to
``document_seen``; changes no branch rows, so the undo history stays.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-21 15:30:32.941594
"""

import collections.abc

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | collections.abc.Sequence[str] | None = "0025"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_seen",
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("design", sa.String(), nullable=False),
        sa.Column("plan", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(["branch_id"], ["branch.id"]),
        sa.PrimaryKeyConstraint("session_id", "branch_id"),
    )
    op.create_table(
        "path_change",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=True),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["branch_id"], ["branch.id"]),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
    )
    op.create_index(
        "ix_path_change_holder", "path_change", ["session_id", "agent_id", "id"]
    )
    op.execute(
        "INSERT INTO document_seen (session_id, branch_id, design, plan)"
        " SELECT c.session_id, b.id, coalesce(c.design_seen, ''),"
        " coalesce(c.plan_seen, '')"
        " FROM session_cursor c JOIN branch b ON b.session_id = c.session_id"
    )
    with op.batch_alter_table("session_cursor", schema=None) as batch_op:
        batch_op.drop_column("plan_seen")
        batch_op.drop_column("design_seen")


def downgrade() -> None:
    with op.batch_alter_table("session_cursor", schema=None) as batch_op:
        batch_op.add_column(sa.Column("design_seen", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("plan_seen", sa.String(), nullable=True))
    op.execute(
        "UPDATE session_cursor SET"
        " design_seen = (SELECT s.design FROM document_seen s JOIN branch b"
        " ON b.id = s.branch_id AND b.session_id = s.session_id"
        " WHERE s.session_id = session_cursor.session_id),"
        " plan_seen = (SELECT s.plan FROM document_seen s JOIN branch b"
        " ON b.id = s.branch_id AND b.session_id = s.session_id"
        " WHERE s.session_id = session_cursor.session_id)"
    )
    op.drop_index("ix_path_change_holder", table_name="path_change")
    op.drop_table("path_change")
    op.drop_table("document_seen")
