"""roles.chat_only and the built-in role "user" (Uživatel): end users who only chat with rooms (/chat)

Revision ID: 0036
Revises: 0035
Create Date: 2026-11-17 15:00:00.000000
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

USER_ROLE = "user"


def upgrade() -> None:
    with op.batch_alter_table("roles", schema=None) as batch_op:
        batch_op.add_column(sa.Column("chat_only", sa.Boolean(), nullable=False, server_default=sa.false()))

    conn = op.get_bind()
    if conn.execute(sa.text("SELECT 1 FROM roles WHERE id = :id"), {"id": USER_ROLE}).first():
        return
    name = "Uživatel"
    taken = {row[0] for row in conn.execute(sa.text("SELECT name FROM roles"))}
    n = 2
    while name in taken:  # a custom role may already use the name
        name = f"Uživatel ({n})"
        n += 1
    conn.execute(
        sa.text(
            "INSERT INTO roles (id, name, description, is_admin, builtin, chat_only, rules, limits, created_at) "
            "VALUES (:id, :name, :d, 0, 1, 1, :r, '{}', :t)"
        ),
        {
            "id": USER_ROLE,
            "name": name,
            "d": "Jen používá pokoje v jednoduchém chatu – bez návrháře pokojů, agentů a nástrojů.",
            "r": json.dumps([{"area": "rooms", "scope": "all", "ids": [], "level": "use"}]),
            "t": datetime.now(UTC).isoformat(sep=" "),
        },
    )


def downgrade() -> None:
    conn = op.get_bind()
    if not conn.execute(sa.text("SELECT 1 FROM users WHERE role_id = :id"), {"id": USER_ROLE}).first():
        conn.execute(sa.text("DELETE FROM roles WHERE id = :id"), {"id": USER_ROLE})
    with op.batch_alter_table("roles", schema=None) as batch_op:
        batch_op.drop_column("chat_only")
