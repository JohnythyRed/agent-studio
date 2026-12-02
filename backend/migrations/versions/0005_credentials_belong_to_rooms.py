"""API keys belong to rooms (or stay global)

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-23

Before: keys were global and rooms referenced them through rooms.credential_ids.
After:  credentials.room_id (NULL = global key); a room's keys are deleted with the room.

Data: a key attached to one room moves into it, a key shared by several rooms is copied into each,
keys attached to no room stay global. Agents pointing at a key of another room get a copy in their
own room, so every agent keeps working with the same key.
"""

import json
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("credentials", schema=None) as batch_op:
        batch_op.add_column(sa.Column("room_id", sa.String(length=32), nullable=True))

    conn = op.get_bind()
    cols = [r[1] for r in conn.execute(sa.text("PRAGMA table_info(credentials)"))]
    # original credential id -> {room id: id of the key living in that room}
    placed: dict[str, dict[str, str]] = {}

    def place(cred_id: str, room_id: str) -> str | None:
        rooms = placed.setdefault(cred_id, {})
        if room_id in rooms:
            return rooms[room_id]
        row = conn.execute(sa.text("SELECT * FROM credentials WHERE id = :id"), {"id": cred_id}).mappings().first()
        if row is None:
            return None
        if not rooms:
            conn.execute(sa.text("UPDATE credentials SET room_id = :r WHERE id = :id"), {"r": room_id, "id": cred_id})
            rooms[room_id] = cred_id
        else:
            data = {**dict(row), "id": uuid.uuid4().hex, "room_id": room_id}
            conn.execute(
                sa.text(f"INSERT INTO credentials ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})"),
                data,
            )
            rooms[room_id] = data["id"]
        return rooms[room_id]

    for room_id, raw in conn.execute(sa.text("SELECT id, credential_ids FROM rooms ORDER BY created_at")).all():
        for cred_id in json.loads(raw or "[]"):
            place(cred_id, room_id)

    for agent_id, agent_room, cred_id in conn.execute(
        sa.text("SELECT id, room_id, credential_id FROM agents WHERE credential_id IS NOT NULL")
    ).all():
        if cred_id not in placed:
            continue  # still a global key: agents may keep using it
        new_id = place(cred_id, agent_room)
        conn.execute(sa.text("UPDATE agents SET credential_id = :c WHERE id = :a"), {"c": new_id, "a": agent_id})

    with op.batch_alter_table("credentials", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_credentials_room_id"), ["room_id"], unique=False)
        batch_op.create_foreign_key("fk_credentials_room_id_rooms", "rooms", ["room_id"], ["id"], ondelete="CASCADE")
    with op.batch_alter_table("rooms", schema=None) as batch_op:
        batch_op.drop_column("credential_ids")


def downgrade() -> None:
    with op.batch_alter_table("rooms", schema=None) as batch_op:
        batch_op.add_column(sa.Column("credential_ids", sa.JSON(), nullable=False, server_default="[]"))
    conn = op.get_bind()
    for room_id in [r[0] for r in conn.execute(sa.text("SELECT id FROM rooms"))]:
        ids = [r[0] for r in conn.execute(sa.text("SELECT id FROM credentials WHERE room_id = :r"), {"r": room_id})]
        conn.execute(
            sa.text("UPDATE rooms SET credential_ids = :c WHERE id = :r"), {"c": json.dumps(ids), "r": room_id}
        )
    with op.batch_alter_table("credentials", schema=None) as batch_op:
        batch_op.drop_constraint("fk_credentials_room_id_rooms", type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_credentials_room_id"))
        batch_op.drop_column("room_id")
