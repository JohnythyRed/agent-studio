"""tasks: checklist (subtasks), dependencies, recurrence

Revision ID: 0026
Revises: 0025
Create Date: 2026-10-26 08:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("checklist", sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("depends_on", sa.JSON(), nullable=False, server_default="[]"))
        batch.add_column(sa.Column("recurrence", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("series_id", sa.String(length=32), nullable=True))
        batch.create_index("ix_tasks_series_id", ["series_id"])


def downgrade() -> None:
    with op.batch_alter_table("tasks") as batch:
        batch.drop_index("ix_tasks_series_id")
        batch.drop_column("series_id")
        batch.drop_column("recurrence")
        batch.drop_column("depends_on")
        batch.drop_column("checklist")
