"""room records (records.py): numbered rows agents keep across runs

Revision ID: 0034
Revises: 0033
Create Date: 2026-11-13 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "room_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.String(32), sa.ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False),
        sa.Column("table_name", sa.String(64), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(500), nullable=False),
        sa.Column("key_norm", sa.String(500), nullable=False),
        sa.Column("status", sa.String(60), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("run_id", sa.String(32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("room_id", "table_name", "key_norm", name="uq_room_record_key"),
        sa.UniqueConstraint("room_id", "table_name", "number", name="uq_room_record_number"),
    )
    op.create_index("ix_room_records_room_id", "room_records", ["room_id"])
    op.create_index("ix_room_records_status", "room_records", ["status"])
    op.create_index("ix_room_records_created_at", "room_records", ["created_at"])


def downgrade() -> None:
    op.drop_table("room_records")
