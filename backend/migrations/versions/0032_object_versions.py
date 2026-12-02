"""object_versions: history of room settings and custom tools

Revision ID: 0032
Revises: 0031
Create Date: 2026-10-27 09:00:00.000000
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "object_versions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("object_id", sa.String(32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("user_id", sa.String(32), nullable=True),
        sa.Column("note", sa.String(300), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_object_versions_object", "object_versions", ["kind", "object_id", "version"])
    # The current state of what exists becomes its first version, so the next change can be undone.
    room_fields = (
        "name",
        "description",
        "strategy",
        "config",
        "limits",
        "approvals_enabled",
        "kb_ids",
        "parent_room_id",
        "floor_id",
    )
    tool_fields = (
        "name",
        "label",
        "description",
        "kind",
        "params",
        "config",
        "requires_approval",
        "allow_private",
        "enabled",
    )
    json_cols = {"config", "limits", "kb_ids", "params"}

    def table(name, fields, extra=()):
        cols = [sa.column("id", sa.String)] + [
            sa.column(f, sa.JSON if f in json_cols else sa.String) for f in (*fields, *extra)
        ]
        return sa.table(name, *cols)

    versions = sa.table(
        "object_versions",
        sa.column("kind", sa.String),
        sa.column("object_id", sa.String),
        sa.column("version", sa.Integer),
        sa.column("snapshot", sa.JSON),
        sa.column("note", sa.String),
        sa.column("created_at", sa.DateTime),
    )
    bind = op.get_bind()
    now = datetime.now(UTC).replace(tzinfo=None)
    bools = {"approvals_enabled", "requires_approval", "allow_private", "enabled"}
    rows = []
    for name, kind, fields, extra in (
        ("rooms", "room", room_fields, ()),
        ("custom_tools", "custom_tool", tool_fields, ("version",)),
    ):
        for row in bind.execute(sa.select(table(name, fields, extra))).mappings():
            snap = {f: (bool(int(row[f])) if f in bools and row[f] is not None else row[f]) for f in fields}
            if kind == "room" and isinstance(snap.get("config"), dict):
                snap["config"] = {k: v for k, v in snap["config"].items() if k != "approval_rules"}
            number = int(row["version"] or 1) if kind == "custom_tool" else 1
            rows.append(
                {
                    "kind": kind,
                    "object_id": row["id"],
                    "version": number,
                    "snapshot": snap,
                    "note": "",
                    "created_at": now,
                }
            )
    if rows:
        op.bulk_insert(versions, rows)


def downgrade() -> None:
    op.drop_index("ix_object_versions_object", table_name="object_versions")
    op.drop_table("object_versions")
