"""web atlas: elements inside a list item (atlas_elements.within)

Revision ID: 0038
Revises: 0037
Create Date: 2026-11-19 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("atlas_elements", schema=None) as batch_op:
        batch_op.add_column(sa.Column("within", sa.String(80), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("atlas_elements", schema=None) as batch_op:
        batch_op.drop_column("within")
