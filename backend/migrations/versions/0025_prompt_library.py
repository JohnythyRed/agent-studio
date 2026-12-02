"""prompt library: categories (kinds of agents), prompts, their versions

Revision ID: 0025
Revises: 0024
Create Date: 2026-10-25 21:00:00.000000
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CATEGORIES = [
    ("general", "Obecné", "Pro všechny agenty (styl, pravidla firmy).", True),
    ("manager", "Manažer", "Řízení týmu, rozdělování práce, shrnutí.", False),
    ("developer", "Vývojář", "Programování, testy, revize kódu.", False),
    ("marketing", "Marketing", "Texty, kampaně, sociální sítě.", False),
    ("analyst", "Analytik", "Data, rešerše, reporty.", False),
    ("support", "Podpora", "Komunikace se zákazníky.", False),
]


def upgrade() -> None:
    categories = op.create_table(
        "prompt_categories",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("universal", sa.Boolean(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "prompt_snippets",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("category_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["category_id"], ["prompt_categories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_prompt_snippets_category_id", "prompt_snippets", ["category_id"])
    op.create_table(
        "prompt_snippet_versions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("snippet_id", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("author", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["snippet_id"], ["prompt_snippets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_prompt_snippet_versions_snippet_id", "prompt_snippet_versions", ["snippet_id"])
    with op.batch_alter_table("agents") as batch_op:
        batch_op.add_column(sa.Column("prompt_categories", sa.JSON(), nullable=False, server_default="[]"))
        batch_op.add_column(sa.Column("prompts", sa.JSON(), nullable=False, server_default="[]"))
    now = datetime.now(UTC)
    op.bulk_insert(
        categories,
        [
            {"id": cid, "name": name, "description": desc, "universal": universal, "position": i, "created_at": now}
            for i, (cid, name, desc, universal) in enumerate(CATEGORIES)
        ],
    )


def downgrade() -> None:
    with op.batch_alter_table("agents") as batch_op:
        batch_op.drop_column("prompts")
        batch_op.drop_column("prompt_categories")
    op.drop_index("ix_prompt_snippet_versions_snippet_id", table_name="prompt_snippet_versions")
    op.drop_table("prompt_snippet_versions")
    op.drop_index("ix_prompt_snippets_category_id", table_name="prompt_snippets")
    op.drop_table("prompt_snippets")
    op.drop_table("prompt_categories")
