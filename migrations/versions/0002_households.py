"""0002 households: child profiles (tasks T066; data-model.md §3.2).

``children`` holds only the minimal profile (FR-013): an encrypted display name, an age band, and
the household time zone. ``(parent_id, idempotency_key)`` backs the persisted ``POST /children``
idempotency (R-31), and ``(id, parent_id)`` is the target of the composite foreign keys later
tables use to keep a household consistent (R-28). ``created_at`` is stored because the contract
returns it.

Health-only staging stays pinned at revision 0001 and its structure (T257): this revision is
never applied there.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29 12:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import ogk.platform.db.types

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "children",
        sa.Column("id", ogk.platform.db.types.UuidText(length=36), nullable=False),
        sa.Column("parent_id", ogk.platform.db.types.UuidText(length=36), nullable=False),
        sa.Column("display_name_enc", sa.LargeBinary(), nullable=False),
        sa.Column("age_band", sa.String(length=16), nullable=False),
        sa.Column("time_zone", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=36), nullable=True),
        sa.Column("request_hash", sa.LargeBinary(length=32), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", ogk.platform.db.types.UtcDateTime(length=27), nullable=False),
        sa.Column("updated_at", ogk.platform.db.types.UtcDateTime(length=27), nullable=False),
        sa.CheckConstraint(
            "age_band IN ('UNDER_6','AGE_6_11','AGE_12_14','AGE_15_17')",
            name=op.f("ck_children_age_band"),
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["users.id"],
            name=op.f("fk_children_parent_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_children")),
        sa.UniqueConstraint("id", "parent_id", name=op.f("uq_children_id_parent_id")),
        sa.UniqueConstraint(
            "parent_id", "idempotency_key", name=op.f("uq_children_parent_id_idempotency_key")
        ),
    )
    with op.batch_alter_table("children", schema=None) as batch_op:
        batch_op.create_index("ix_children_parent_id", ["parent_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("children", schema=None) as batch_op:
        batch_op.drop_index("ix_children_parent_id")
    op.drop_table("children")
