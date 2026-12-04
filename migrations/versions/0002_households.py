"""0002 households: child profiles, household audit, session activity (T066, T261).

- ``children`` holds only the minimal profile (FR-013): an encrypted display name, an age band, and
  the household time zone. ``(parent_id, idempotency_key)`` backs the persisted ``POST /children``
  idempotency (R-31), and ``(id, parent_id)`` is the target of the composite foreign keys later
  tables use to keep a household consistent (R-28). ``created_at`` is stored because the contract
  returns it; ``deleted_at`` is the soft-delete marker for child deletion (FR-079a, R-26).
- ``household_audit_records`` (FR-073a, R-14) is append-only: UPDATE is always refused, DELETE only
  while the owning parent is ``PURGING`` (the same rule as ``policy_audit_records``).
- ``sessions.last_used_at`` backs the 30-minute idle timeout (FR-005, R-08). Existing sessions get
  their ``created_at``. ``sessions`` has no triggers, so the batch rebuild loses nothing.

This revision was amended by T261 before it was ever released.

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


TRIGGERS = (
    """CREATE TRIGGER household_audit_records_no_update BEFORE UPDATE ON household_audit_records
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only'); END""",
    """CREATE TRIGGER household_audit_records_no_delete BEFORE DELETE ON household_audit_records
    WHEN NOT EXISTS (SELECT 1 FROM users WHERE id = OLD.parent_id AND status = 'PURGING')
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only (delete only while purging)'); END""",
)
TRIGGER_NAMES = ("household_audit_records_no_update", "household_audit_records_no_delete")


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
        sa.Column("deleted_at", ogk.platform.db.types.UtcDateTime(length=27), nullable=True),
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

    op.create_table(
        "household_audit_records",
        sa.Column("id", ogk.platform.db.types.UuidText(length=36), nullable=False),
        sa.Column("parent_id", ogk.platform.db.types.UuidText(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", ogk.platform.db.types.UuidText(length=36), nullable=False),
        sa.Column("actor_user_id", ogk.platform.db.types.UuidText(length=36), nullable=False),
        sa.Column("occurred_at", ogk.platform.db.types.UtcDateTime(length=27), nullable=False),
        sa.Column("source_ip_enc", sa.LargeBinary(), nullable=False),
        sa.Column("previous_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("prev_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("record_hash", sa.LargeBinary(length=32), nullable=False),
        sa.CheckConstraint(
            "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED','CHILD_DELETED')",
            name=op.f("ck_household_audit_records_action"),
        ),
        sa.CheckConstraint(
            "target_type IN ('PARENT_ACCOUNT','CHILD')",
            name=op.f("ck_household_audit_records_target_type"),
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["users.id"],
            name=op.f("fk_household_audit_records_parent_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_household_audit_records")),
        sa.UniqueConstraint(
            "parent_id", "seq", name=op.f("uq_household_audit_records_parent_id_seq")
        ),
    )
    with op.batch_alter_table("household_audit_records", schema=None) as batch_op:
        batch_op.create_index(
            "ix_household_audit_records_parent_id_occurred_at",
            ["parent_id", "occurred_at"],
            unique=False,
        )
    for ddl in TRIGGERS:
        op.execute(ddl)

    with op.batch_alter_table("sessions", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("last_used_at", ogk.platform.db.types.UtcDateTime(length=27), nullable=True)
        )
    op.execute("UPDATE sessions SET last_used_at = created_at")
    with op.batch_alter_table("sessions", schema=None) as batch_op:
        batch_op.alter_column(
            "last_used_at",
            existing_type=ogk.platform.db.types.UtcDateTime(length=27),
            nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("sessions", schema=None) as batch_op:
        batch_op.drop_column("last_used_at")
    for name in TRIGGER_NAMES:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    with op.batch_alter_table("household_audit_records", schema=None) as batch_op:
        batch_op.drop_index("ix_household_audit_records_parent_id_occurred_at")
    op.drop_table("household_audit_records")
    with op.batch_alter_table("children", schema=None) as batch_op:
        batch_op.drop_index("ix_children_parent_id")
    op.drop_table("children")
