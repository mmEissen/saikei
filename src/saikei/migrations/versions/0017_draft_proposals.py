"""draft proposals

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-28 12:00:00
"""

import collections.abc
import json

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | collections.abc.Sequence[str] | None = "0016"
branch_labels: str | collections.abc.Sequence[str] | None = None
depends_on: str | collections.abc.Sequence[str] | None = None


def upgrade() -> None:
    # A proposal holds a list of changes: one operation and summary become lists, and the
    # output is gone (ids are printed while drafting). Rows change, so the undo history
    # goes (AGENTS.md).
    with op.batch_alter_table("proposal") as batch_op:
        batch_op.add_column(sa.Column("operations", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("summaries", sa.JSON(), nullable=True))
    connection = op.get_bind()
    rows = connection.execute(
        sa.text("SELECT id, operation, arguments, summary FROM proposal")
    ).all()
    for row in rows:
        arguments = (
            json.loads(row.arguments)
            if isinstance(row.arguments, str)
            else row.arguments
        )
        connection.execute(
            sa.text(
                "UPDATE proposal SET operations = :operations, summaries = :summaries "
                "WHERE id = :id"
            ),
            {
                "id": row.id,
                "operations": json.dumps(
                    [{"operation": row.operation, "arguments": arguments}]
                ),
                "summaries": json.dumps([row.summary]),
            },
        )
    with op.batch_alter_table("proposal") as batch_op:
        batch_op.alter_column("operations", nullable=False)
        batch_op.alter_column("summaries", nullable=False)
        batch_op.drop_column("operation")
        batch_op.drop_column("arguments")
        batch_op.drop_column("summary")
        batch_op.drop_column("output")
    connection.execute(sa.text("DELETE FROM change"))


def downgrade() -> None:
    with op.batch_alter_table("proposal") as batch_op:
        batch_op.add_column(sa.Column("operation", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("arguments", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("summary", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("output", sa.String(), nullable=True))
    connection = op.get_bind()
    connection.execute(sa.text("DELETE FROM proposal WHERE status = 'draft'"))
    rows = connection.execute(
        sa.text("SELECT id, operations, summaries FROM proposal")
    ).all()
    for row in rows:
        operations = json.loads(row.operations)
        summaries = json.loads(row.summaries)
        connection.execute(
            sa.text(
                "UPDATE proposal SET operation = :operation, arguments = :arguments, "
                "summary = :summary WHERE id = :id"
            ),
            {
                "id": row.id,
                "operation": operations[0]["operation"],
                "arguments": json.dumps(operations[0]["arguments"]),
                "summary": "; ".join(summaries),
            },
        )
    with op.batch_alter_table("proposal") as batch_op:
        batch_op.alter_column("operation", nullable=False)
        batch_op.alter_column("arguments", nullable=False)
        batch_op.alter_column("summary", nullable=False)
        batch_op.drop_column("operations")
        batch_op.drop_column("summaries")
