"""shared catalog of templates, prompts and custom tools

Revision ID: a003
Revises: a002
Create Date: 2026-10-27 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a003"
down_revision: str | None = "a002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "catalog_items",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source_building_id", sa.String(length=32), nullable=True),
        sa.Column("source_building_name", sa.String(length=200), nullable=False),
        sa.Column("published_by", sa.String(length=32), nullable=True),
        sa.Column("published_by_name", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_catalog_items_kind", "catalog_items", ["kind"])


def downgrade() -> None:
    op.drop_index("ix_catalog_items_kind", table_name="catalog_items")
    op.drop_table("catalog_items")
