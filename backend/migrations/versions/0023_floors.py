"""floors (groups of rooms)

Revision ID: 0023
Revises: 0022
Create Date: 2026-10-25 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


RENAMED = {
    "Spravuje rooms, agenty a znalosti; vidí klíče modelů (bez jejich hodnoty) a útratu.": (
        "Spravuje pokoje, agenty a znalosti; vidí klíče modelů (bez jejich hodnoty) a útratu."
    ),
    "Spouští rooms a pracuje s výsledky, nic nemění.": "Spouští pokoje a pracuje s výsledky, nic nemění.",
    "Jen prohlíží rooms a znalosti.": "Jen prohlíží pokoje a znalosti.",
}


def upgrade() -> None:
    op.create_table(
        "floors",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("rooms") as batch_op:
        batch_op.add_column(sa.Column("floor_id", sa.String(length=32), nullable=True))
        batch_op.create_index("ix_rooms_floor_id", ["floor_id"])
        batch_op.create_foreign_key("fk_rooms_floor_id", "floors", ["floor_id"], ["id"], ondelete="SET NULL")
    # The Czech UI now calls rooms "pokoje": update the built-in role descriptions (only if unchanged).
    roles = sa.table("roles", sa.column("description", sa.String))
    for old, new in RENAMED.items():
        op.execute(roles.update().where(roles.c.description == old).values(description=new))


def downgrade() -> None:
    with op.batch_alter_table("rooms") as batch_op:
        batch_op.drop_constraint("fk_rooms_floor_id", type_="foreignkey")
        batch_op.drop_index("ix_rooms_floor_id")
        batch_op.drop_column("floor_id")
    op.drop_table("floors")
