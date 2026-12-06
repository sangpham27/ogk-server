"""0004 every household audit writer states its actor and hash version (T296; FR-022a, R-14).

0003 gave ``household_audit_records.actor_type`` the default ``'PARENT'`` and ``hash_version``
the default 1, so that writers from before 0003 stayed valid. Every writer now states both, so
both defaults are dropped: an entry without either column is rejected (NOT NULL) instead of
silently becoming a version-1 parent entry.

SQLite cannot drop a column default in place, so the table is rebuilt the way 0003 rebuilt it:
create, copy every row in its original order, compare counts, drop, then re-create the index and
both triggers. The definition is copied here rather than imported, so this revision stays a fixed
snapshot. The downgrade restores the exact 0003 table, defaults included.

Raw SQL justification (Constitution V): SQLite triggers cannot be expressed through SQLAlchemy
constructs, and a rebuilt table loses its triggers.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05 18:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import ogk.platform.db.types

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Uuid = ogk.platform.db.types.UuidText
Ts = ogk.platform.db.types.UtcDateTime

TABLE = "household_audit_records"
TRIGGERS = (
    """CREATE TRIGGER household_audit_records_no_update BEFORE UPDATE ON household_audit_records
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only'); END""",
    """CREATE TRIGGER household_audit_records_no_delete BEFORE DELETE ON household_audit_records
    WHEN NOT EXISTS (SELECT 1 FROM users WHERE id = OLD.parent_id AND status = 'PURGING')
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only (delete only while purging)'); END""",
)
TRIGGER_NAMES = ("household_audit_records_no_update", "household_audit_records_no_delete")
INDEX = ("ix_household_audit_records_parent_id_occurred_at", ["parent_id", "occurred_at"])
ACTIONS = (
    "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED',"
    "'CHILD_DELETED','ENROLLMENT_CODE_ISSUED','DEVICE_ENROLLED','DEVICE_RENAMED',"
    "'DEVICE_REVOKED','DEVICE_REMOVED')"
)
ACTOR_IDENTITY = (
    "(actor_type = 'PARENT' AND actor_user_id IS NOT NULL AND actor_device_id IS NULL)"
    " OR (actor_type = 'DEVICE' AND actor_device_id IS NOT NULL AND actor_user_id IS NULL)"
    " OR (actor_type = 'SYSTEM' AND actor_user_id IS NULL AND actor_device_id IS NULL)"
)
COLUMNS = (
    "id, parent_id, seq, action, target_type, target_id, actor_type, actor_user_id,"
    " actor_device_id, occurred_at, source_ip_enc, previous_value, new_value, prev_hash,"
    " record_hash, hash_version"
)


def _create(name: str, *, defaults: bool) -> None:
    """The 0003 definition; ``defaults`` keeps its ``actor_type`` and ``hash_version`` defaults."""
    actor_default = {"server_default": sa.text("'PARENT'")} if defaults else {}
    version_default = {"server_default": sa.text("1")} if defaults else {}
    op.create_table(
        name,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", Uuid(length=36), nullable=False),
        sa.Column("actor_type", sa.String(length=16), nullable=False, **actor_default),
        sa.Column("actor_user_id", Uuid(length=36), nullable=True),
        sa.Column("actor_device_id", Uuid(length=36), nullable=True),
        sa.Column("occurred_at", Ts(length=27), nullable=False),
        sa.Column("source_ip_enc", sa.LargeBinary(), nullable=True),
        sa.Column("previous_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("prev_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("record_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("hash_version", sa.Integer(), nullable=False, **version_default),
        sa.CheckConstraint(ACTIONS, name=op.f("ck_household_audit_records_action")),
        sa.CheckConstraint(
            "target_type IN ('PARENT_ACCOUNT','CHILD','DEVICE','ENROLLMENT_CODE')",
            name=op.f("ck_household_audit_records_target_type"),
        ),
        sa.CheckConstraint(
            "actor_type IN ('PARENT','DEVICE','SYSTEM')",
            name=op.f("ck_household_audit_records_actor_type"),
        ),
        sa.CheckConstraint(ACTOR_IDENTITY, name=op.f("ck_household_audit_records_actor_identity")),
        sa.CheckConstraint(
            "actor_type = 'SYSTEM' OR source_ip_enc IS NOT NULL",
            name=op.f("ck_household_audit_records_actor_has_source_ip"),
        ),
        sa.CheckConstraint(
            "hash_version IN (1, 2)", name=op.f("ck_household_audit_records_hash_version")
        ),
        sa.CheckConstraint(
            "hash_version = 2 OR actor_type = 'PARENT'",
            name=op.f("ck_household_audit_records_hash_version_1_is_parent"),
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


def _count(table: str) -> int:
    sql = f"SELECT count(*) FROM {table}"  # noqa: S608 - fixed table names of this revision
    return int(op.get_bind().exec_driver_sql(sql).scalar_one())


def _rebuild(*, defaults: bool) -> None:
    """Recreate the table, copying every row in its original order."""
    old = f"_{TABLE}_before_0004_change"
    for name in TRIGGER_NAMES:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index(INDEX[0], table_name=TABLE)
    op.rename_table(TABLE, old)
    _create(TABLE, defaults=defaults)
    op.execute(
        f"INSERT INTO {TABLE} ({COLUMNS}) SELECT {COLUMNS} FROM {old} ORDER BY rowid"  # noqa: S608 - fixed names
    )
    copied, original = _count(TABLE), _count(old)
    if copied != original:  # pragma: no cover - defensive; the transaction is rolled back
        raise RuntimeError(f"0004: copied {copied} of {original} rows of {TABLE}")
    op.drop_table(old)
    op.create_index(INDEX[0], TABLE, INDEX[1])
    for ddl in TRIGGERS:
        op.execute(ddl)


def upgrade() -> None:
    _rebuild(defaults=False)


def downgrade() -> None:
    _rebuild(defaults=True)
