"""web atlas (atlas.py): sites, pages, elements, tasks, script versions and runs of the web automation rooms

Revision ID: 0037
Revises: 0036
Create Date: 2026-11-19 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _dt(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "atlas_sites",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("domain", sa.String(255), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("needs_login", sa.Boolean(), nullable=False),
        _dt("created_at"),
        _dt("updated_at"),
    )
    op.create_table(
        "atlas_pages",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("site_id", sa.String(32), sa.ForeignKey("atlas_sites.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("page_type", sa.String(60), nullable=False),
        sa.Column("url_pattern", sa.String(1000), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("snapshot_path", sa.String(500), nullable=False),
        sa.Column("screenshot_path", sa.String(500), nullable=False),
        sa.Column("snapshot_hash", sa.String(64), nullable=False),
        _dt("explored_at"),
        sa.UniqueConstraint("site_id", "key", name="uq_atlas_page_key"),
    )
    op.create_index("ix_atlas_pages_site_id", "atlas_pages", ["site_id"])
    op.create_table(
        "atlas_elements",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("page_id", sa.String(32), sa.ForeignKey("atlas_pages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("role", sa.String(60), nullable=False),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("locators", sa.JSON(), nullable=False),
        sa.Column("sensitive", sa.String(20), nullable=False),
        _dt("verified_at", nullable=True),
        sa.UniqueConstraint("page_id", "key", name="uq_atlas_element_key"),
    )
    op.create_index("ix_atlas_elements_page_id", "atlas_elements", ["page_id"])
    op.create_table(
        "atlas_tasks",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("site_id", sa.String(32), sa.ForeignKey("atlas_sites.id", ondelete="CASCADE"), nullable=False),
        sa.Column("room_id", sa.String(32), sa.ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True),
        sa.Column("user_id", sa.String(32), nullable=True),
        sa.Column("key", sa.String(80), nullable=False, unique=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("default_params", sa.JSON(), nullable=False),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("trigger", sa.JSON(), nullable=False),
        sa.Column("timezone", sa.String(60), nullable=False),
        _dt("next_run_at", nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("active_version", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("fail_streak", sa.Integer(), nullable=False),
        _dt("created_at"),
        _dt("updated_at"),
    )
    op.create_index("ix_atlas_tasks_site_id", "atlas_tasks", ["site_id"])
    op.create_table(
        "atlas_script_versions",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("task_id", sa.String(32), sa.ForeignKey("atlas_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("author", sa.String(200), nullable=False),
        sa.Column("test_ok", sa.Boolean(), nullable=True),
        _dt("created_at"),
        sa.UniqueConstraint("task_id", "version", name="uq_atlas_script_version"),
    )
    op.create_index("ix_atlas_script_versions_task_id", "atlas_script_versions", ["task_id"])
    op.create_table(
        "atlas_runs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("task_id", sa.String(32), sa.ForeignKey("atlas_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("trigger", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("step", sa.String(300), nullable=False),
        sa.Column("url", sa.String(1000), nullable=False),
        sa.Column("snapshot_path", sa.String(500), nullable=False),
        sa.Column("screenshot_path", sa.String(500), nullable=False),
        sa.Column("logs", sa.JSON(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        _dt("created_at"),
    )
    op.create_index("ix_atlas_runs_task_id", "atlas_runs", ["task_id"])
    op.create_index("ix_atlas_runs_created_at", "atlas_runs", ["created_at"])


def downgrade() -> None:
    for table in ("atlas_runs", "atlas_script_versions", "atlas_tasks", "atlas_elements", "atlas_pages", "atlas_sites"):
        op.drop_table(table)
