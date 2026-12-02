"""accounts: the look of the app (theme)

Revision ID: a004
Revises: a003
Create Date: 2026-10-27 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a004"
down_revision: str | None = "a003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("accounts") as batch:
        batch.add_column(sa.Column("theme", sa.String(length=20), nullable=False, server_default="auto"))


def downgrade() -> None:
    with op.batch_alter_table("accounts") as batch:
        batch.drop_column("theme")
