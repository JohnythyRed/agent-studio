"""agents belong to rooms; every room has a manager

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-23

Before: agents were global and rooms referenced them through room_members.
After:  agents.room_id; the room's lead (manager) is one of its own agents.

Data: an agent used in several rooms is copied into each of them, rooms without a lead get a
manager, and agents that were in no room move to a new room "Nezařazení agenti" so nothing is lost.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MANAGER_PROMPT = (
    "Jsi manažer týmu. Rozlož úkol na jasné kroky, deleguj je nejvhodnějším členům týmu "
    "a nakonec sestav ucelenou, přehlednou odpověď. Jednoduché věci udělej sám."
)


def _new_id() -> str:
    return uuid.uuid4().hex


def _now() -> str:
    return datetime.now(UTC).isoformat(" ")


def upgrade() -> None:
    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.add_column(sa.Column("room_id", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("position", sa.Integer(), nullable=False, server_default="0"))

    conn = op.get_bind()
    agent_cols = [r[1] for r in conn.execute(sa.text("PRAGMA table_info(agents)"))]

    def clone(agent_id: str, room_id: str, position: int) -> str:
        row = conn.execute(sa.text("SELECT * FROM agents WHERE id = :id"), {"id": agent_id}).mappings().one()
        data = dict(row)
        data.update(id=_new_id(), room_id=room_id, position=position)
        cols = ", ".join(agent_cols)
        conn.execute(sa.text(f"INSERT INTO agents ({cols}) VALUES ({', '.join(':' + c for c in agent_cols)})"), data)
        return data["id"]

    def create_manager(room_id: str) -> str:
        agent_id = _new_id()
        conn.execute(
            sa.text(
                "INSERT INTO agents (id, room_id, position, name, description, system_prompt, provider, model, "
                "params, tools, mcp, max_steps, color, created_at, updated_at) VALUES (:id, :room, 0, 'Manažer', "
                "'Vede tým, rozděluje práci a skládá výsledek', :prompt, 'mock', 'demo', '{}', '[]', '[]', 20, "
                "'#6d5efc', :now, :now)"
            ),
            {"id": agent_id, "room": room_id, "prompt": MANAGER_PROMPT, "now": _now()},
        )
        return agent_id

    rooms = conn.execute(sa.text("SELECT id, lead_agent_id FROM rooms ORDER BY created_at")).all()
    for room_id, lead_id in rooms:
        members = [
            r[0]
            for r in conn.execute(
                sa.text("SELECT agent_id FROM room_members WHERE room_id = :r ORDER BY position"), {"r": room_id}
            )
        ]
        ordered = list(dict.fromkeys([*([lead_id] if lead_id else []), *members]))
        new_lead = None
        for position, agent_id in enumerate(ordered):
            owner = conn.execute(sa.text("SELECT room_id FROM agents WHERE id = :id"), {"id": agent_id}).scalar()
            if owner is None:
                conn.execute(
                    sa.text("UPDATE agents SET room_id = :r, position = :p WHERE id = :id"),
                    {"r": room_id, "p": position, "id": agent_id},
                )
                own_id = agent_id
            else:
                own_id = clone(agent_id, room_id, position)
            if agent_id == lead_id:
                new_lead = own_id
        if new_lead is None:
            conn.execute(sa.text("UPDATE agents SET position = position + 1 WHERE room_id = :r"), {"r": room_id})
            new_lead = create_manager(room_id)
        conn.execute(sa.text("UPDATE rooms SET lead_agent_id = :a WHERE id = :r"), {"a": new_lead, "r": room_id})

    orphans = [r[0] for r in conn.execute(sa.text("SELECT id FROM agents WHERE room_id IS NULL ORDER BY name"))]
    if orphans:
        room_id = _new_id()
        conn.execute(
            sa.text(
                "INSERT INTO rooms (id, name, description, strategy, config, limits, approvals_enabled, "
                "credential_ids, kb_ids, created_at, updated_at) VALUES (:id, 'Nezařazení agenti', "
                "'Agenti, kteří před aktualizací nebyli v žádném roomu', 'manager', '{}', '{}', 1, '[]', '[]', "
                ":now, :now)"
            ),
            {"id": room_id, "now": _now()},
        )
        lead = create_manager(room_id)
        conn.execute(sa.text("UPDATE rooms SET lead_agent_id = :a WHERE id = :r"), {"a": lead, "r": room_id})
        for position, agent_id in enumerate(orphans, 1):
            conn.execute(
                sa.text("UPDATE agents SET room_id = :r, position = :p WHERE id = :id"),
                {"r": room_id, "p": position, "id": agent_id},
            )

    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.alter_column("room_id", existing_type=sa.String(length=32), nullable=False)
        batch_op.create_index(batch_op.f("ix_agents_room_id"), ["room_id"], unique=False)
        batch_op.create_foreign_key("fk_agents_room_id_rooms", "rooms", ["room_id"], ["id"], ondelete="CASCADE")
    op.drop_table("room_members")


def downgrade() -> None:
    op.create_table(
        "room_members",
        sa.Column("room_id", sa.String(length=32), nullable=False),
        sa.Column("agent_id", sa.String(length=32), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["room_id"], ["rooms.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("room_id", "agent_id"),
    )
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT a.id, a.room_id, a.position FROM agents a JOIN rooms r ON r.id = a.room_id "
            "WHERE r.lead_agent_id IS NULL OR r.lead_agent_id != a.id"
        )
    ).all()
    for agent_id, room_id, position in rows:
        conn.execute(
            sa.text("INSERT INTO room_members (room_id, agent_id, position) VALUES (:r, :a, :p)"),
            {"r": room_id, "a": agent_id, "p": position},
        )
    with op.batch_alter_table("agents", schema=None) as batch_op:
        batch_op.drop_constraint("fk_agents_room_id_rooms", type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_agents_room_id"))
        batch_op.drop_column("position")
        batch_op.drop_column("room_id")
