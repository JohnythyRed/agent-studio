"""task due date history, creator of API tokens

Revision ID: 0021
Revises: 0020
Create Date: 2026-10-25 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.add_column(sa.Column("due_history", sa.JSON(), nullable=False, server_default="[]"))
    with op.batch_alter_table("api_tokens") as batch_op:
        batch_op.add_column(sa.Column("created_by", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("api_tokens") as batch_op:
        batch_op.drop_column("created_by")
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_column("due_history")
