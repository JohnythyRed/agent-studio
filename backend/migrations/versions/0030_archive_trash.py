"""archive and trash for rooms, conversations and tasks

Revision ID: 0030
Revises: 0029
Create Date: 2026-10-26 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("rooms", "conversations", "tasks")


def upgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("archived_at", sa.DateTime(), nullable=True))
            batch.add_column(sa.Column("deleted_at", sa.DateTime(), nullable=True))
            batch.add_column(sa.Column("deleted_by", sa.String(length=32), nullable=True))
            batch.create_index(f"ix_{table}_deleted_at", ["deleted_at"])


def downgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            batch.drop_index(f"ix_{table}_deleted_at")
            batch.drop_column("deleted_by")
            batch.drop_column("deleted_at")
            batch.drop_column("archived_at")
