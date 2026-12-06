"""0003 devices: enrollment, device identity, credentials, device audit (T088, T283).

data-model.md §3.3, §3.9, §6; research R-10, R-14; spec FR-016a, FR-019 to FR-022a.

- New tables: ``devices``, ``enrollment_codes`` (with ``consent_at`` and ``created_at``),
  ``device_credentials``, ``device_status``, ``device_daily_usage``. Codes, tokens, and
  fingerprints are stored only as keyed hashes. A fingerprint is unique among ACTIVE devices only,
  so a revoked or removed computer can enroll again as a new device (US2.20).
- ``household_audit_records`` is rebuilt for device changes (FR-022a): new ``actor_type``
  (``PARENT``, ``DEVICE``, ``SYSTEM``) and ``actor_device_id``; ``actor_user_id`` and
  ``source_ip_enc`` become nullable, guarded by CHECKs: each actor type names exactly its own
  actor, and only a ``SYSTEM`` entry may lack a source address. Existing US1 rows are copied
  unchanged and become ``PARENT`` with ``hash_version = 1``; their hash chain is unaffected.
  ``hash_version`` selects the hash formula (research R-14): 1 is the US1 formula, valid for
  PARENT entries only; 2, written for every new entry, also hashes ``actor_type``,
  ``actor_user_id`` and ``actor_device_id``, so rewriting who acted breaks the chain.
  ``actor_type`` defaults to ``PARENT`` and ``hash_version`` to 1, so a writer from before 0003
  stays valid (T296 removes the defaults).
- ``security_events`` is rebuilt to add the ``device_id`` foreign key deferred from 0001.

Raw SQL justification (Constitution V): SQLite triggers cannot be expressed through SQLAlchemy
constructs, and a rebuilt table loses its triggers, so both rebuilt tables get their triggers
re-created here with the exact text of 0001 and 0002. The rebuilds are explicit (create, copy in
row order, compare counts, drop) rather than batch reflection, so the downgrade restores the
original 0001/0002 table definitions exactly.

The downgrade refuses, before changing anything, while device or system audit entries, or any
version-2 entry, exist: 0002 cannot hold the former, cannot verify the latter (it would check them
with the US1 formula), and dropping or re-hashing them would lose or forge audit records. Once the
application has written an entry at 0003, going back means restoring the pre-update backup.

0002 is deployed (VPS, 2026-12-04) and is never edited; everything for US2 lands here.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-05 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import sqlalchemy as sa
from alembic import op

import ogk.platform.db.types

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Uuid = ogk.platform.db.types.UuidText
Ts = ogk.platform.db.types.UtcDateTime

RETENTION_WINDOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-365 days')"

# Exact text of the 0002 triggers (re-created after each rebuild).
HOUSEHOLD_TRIGGERS = (
    """CREATE TRIGGER household_audit_records_no_update BEFORE UPDATE ON household_audit_records
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only'); END""",
    """CREATE TRIGGER household_audit_records_no_delete BEFORE DELETE ON household_audit_records
    WHEN NOT EXISTS (SELECT 1 FROM users WHERE id = OLD.parent_id AND status = 'PURGING')
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only (delete only while purging)'); END""",
)
HOUSEHOLD_TRIGGER_NAMES = ("household_audit_records_no_update", "household_audit_records_no_delete")
HOUSEHOLD_INDEX = ("ix_household_audit_records_parent_id_occurred_at", ["parent_id", "occurred_at"])

# Exact text of the 0001 security_events triggers.
SECURITY_TRIGGERS = (
    """CREATE TRIGGER security_events_pseudonymize_only BEFORE UPDATE ON security_events
    WHEN NOT (NEW.id IS OLD.id AND NEW.type IS OLD.type AND NEW.occurred_at IS OLD.occurred_at
              AND NEW.source_ip_enc IS OLD.source_ip_enc AND NEW.reason_code IS OLD.reason_code
              AND NEW.created_at IS OLD.created_at
              AND (NEW.user_id IS OLD.user_id OR NEW.user_id IS NULL)
              AND (NEW.device_id IS OLD.device_id OR NEW.device_id IS NULL))
    BEGIN SELECT RAISE(ABORT, 'security_events is append-only (only pseudonymization allowed)'); END""",
    f"""CREATE TRIGGER security_events_retention_only BEFORE DELETE ON security_events
    WHEN OLD.occurred_at >= {RETENTION_WINDOW}
    BEGIN SELECT RAISE(ABORT, 'security_events is append-only within the retention window'); END""",
)
SECURITY_TRIGGER_NAMES = ("security_events_pseudonymize_only", "security_events_retention_only")
SECURITY_INDEX = ("ix_security_events_occurred_at", ["occurred_at"])
SECURITY_COLUMNS = (
    "id, type, user_id, device_id, occurred_at, source_ip_enc, reason_code, created_at"
)

HOUSEHOLD_ACTIONS_0002 = "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED','CHILD_DELETED')"
HOUSEHOLD_ACTIONS_0003 = (
    "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED',"
    "'CHILD_DELETED','ENROLLMENT_CODE_ISSUED','DEVICE_ENROLLED','DEVICE_RENAMED',"
    "'DEVICE_REVOKED','DEVICE_REMOVED')"
)
ACTOR_IDENTITY = (
    "(actor_type = 'PARENT' AND actor_user_id IS NOT NULL AND actor_device_id IS NULL)"
    " OR (actor_type = 'DEVICE' AND actor_device_id IS NOT NULL AND actor_user_id IS NULL)"
    " OR (actor_type = 'SYSTEM' AND actor_user_id IS NULL AND actor_device_id IS NULL)"
)
HOUSEHOLD_COMMON = (
    "id, parent_id, seq, action, target_type, target_id, {actor} occurred_at, source_ip_enc,"
    " previous_value, new_value, prev_hash, record_hash"
)


# --------------------------------------------------------------------- table definitions
def _create_household_0002(name: str) -> None:
    """The 0002 definition, verbatim (downgrade target)."""
    op.create_table(
        name,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", Uuid(length=36), nullable=False),
        sa.Column("actor_user_id", Uuid(length=36), nullable=False),
        sa.Column("occurred_at", Ts(length=27), nullable=False),
        sa.Column("source_ip_enc", sa.LargeBinary(), nullable=False),
        sa.Column("previous_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("prev_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("record_hash", sa.LargeBinary(length=32), nullable=False),
        sa.CheckConstraint(HOUSEHOLD_ACTIONS_0002, name=op.f("ck_household_audit_records_action")),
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


def _create_household_0003(name: str) -> None:
    op.create_table(
        name,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", Uuid(length=36), nullable=False),
        # Default PARENT keeps writers from before 0003 valid; the identity CHECK still rejects
        # an entry that names a device, or no one, without its actor type.
        sa.Column(
            "actor_type", sa.String(length=16), server_default=sa.text("'PARENT'"), nullable=False
        ),
        sa.Column("actor_user_id", Uuid(length=36), nullable=True),
        sa.Column("actor_device_id", Uuid(length=36), nullable=True),
        sa.Column("occurred_at", Ts(length=27), nullable=False),
        sa.Column("source_ip_enc", sa.LargeBinary(), nullable=True),
        sa.Column("previous_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("prev_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("record_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("hash_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.CheckConstraint(HOUSEHOLD_ACTIONS_0003, name=op.f("ck_household_audit_records_action")),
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


def _create_security_events(name: str, *, device_fk: bool) -> None:
    """The 0001 definition, verbatim, plus the device FK from 0003 on when asked."""
    constraints: list[sa.schema.SchemaItem] = [
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_security_events_user_id_users"),
            ondelete="SET NULL",
        ),
    ]
    if device_fk:
        constraints.append(
            sa.ForeignKeyConstraint(
                ["device_id"],
                ["devices.id"],
                name=op.f("fk_security_events_device_id_devices"),
                ondelete="SET NULL",
            )
        )
    op.create_table(
        name,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("type", sa.String(length=40), nullable=False),
        sa.Column("user_id", Uuid(length=36), nullable=True),
        sa.Column("device_id", Uuid(length=36), nullable=True),
        sa.Column("occurred_at", Ts(length=27), nullable=False),
        sa.Column("source_ip_enc", sa.LargeBinary(), nullable=True),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", Ts(length=27), nullable=False),
        *constraints,
        sa.PrimaryKeyConstraint("id", name=op.f("pk_security_events")),
    )


def _child_of_household(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["child_id", "parent_id"],
        ["children.id", "children.parent_id"],
        name=op.f(f"fk_{table}_child_id_children"),
        ondelete="CASCADE",
    )


def _create_device_tables() -> None:
    op.create_table(
        "devices",
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("child_id", Uuid(length=36), nullable=False),
        sa.Column("fingerprint_hmac", sa.LargeBinary(length=32), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("agent_version", sa.String(length=64), nullable=False),
        sa.Column("os_version", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("consent_by_user_id", Uuid(length=36), nullable=False),
        sa.Column("consent_at", Ts(length=27), nullable=False),
        sa.Column("consent_text_version", sa.String(length=16), nullable=False),
        sa.Column("command_seq", sa.Integer(), nullable=False),
        sa.Column("enrolled_at", Ts(length=27), nullable=False),
        sa.Column("revoked_at", Ts(length=27), nullable=True),
        sa.Column("removed_at", Ts(length=27), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "status IN ('ACTIVE','DELETION_PENDING','REVOKED','REMOVED')",
            name=op.f("ck_devices_status"),
        ),
        sa.CheckConstraint("length(name) BETWEEN 1 AND 64", name=op.f("ck_devices_name_length")),
        _child_of_household("devices"),
        sa.ForeignKeyConstraint(
            ["consent_by_user_id"],
            ["users.id"],
            name=op.f("fk_devices_consent_by_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_devices")),
    )
    op.create_index(
        "uq_devices_fingerprint_hmac_active",
        "devices",
        ["fingerprint_hmac"],
        unique=True,
        sqlite_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index("ix_devices_child_id_status", "devices", ["child_id", "status"])
    op.create_index("ix_devices_parent_id", "devices", ["parent_id"])

    op.create_table(
        "enrollment_codes",
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("code_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("child_id", Uuid(length=36), nullable=False),
        sa.Column("consent_text_version", sa.String(length=16), nullable=False),
        sa.Column("consent_at", Ts(length=27), nullable=False),
        sa.Column("created_at", Ts(length=27), nullable=False),
        sa.Column("expires_at", Ts(length=27), nullable=False),
        sa.Column("consumed_at", Ts(length=27), nullable=True),
        sa.Column("consumed_device_id", Uuid(length=36), nullable=True),
        sa.Column("revoked_at", Ts(length=27), nullable=True),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_enrollment_codes_expires_after_created")
        ),
        _child_of_household("enrollment_codes"),
        sa.ForeignKeyConstraint(
            ["consumed_device_id"],
            ["devices.id"],
            name=op.f("fk_enrollment_codes_consumed_device_id_devices"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_enrollment_codes")),
        sa.UniqueConstraint("code_hash", name=op.f("uq_enrollment_codes_code_hash")),
    )
    op.create_index(
        "ix_enrollment_codes_parent_id_consumed_at_expires_at",
        "enrollment_codes",
        ["parent_id", "consumed_at", "expires_at"],
    )

    op.create_table(
        "device_credentials",
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("device_id", Uuid(length=36), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("family_id", Uuid(length=36), nullable=False),
        sa.Column("expires_at", Ts(length=27), nullable=False),
        sa.Column("used_at", Ts(length=27), nullable=True),
        sa.Column("rotation_key", sa.String(length=36), nullable=True),
        sa.Column("replaced_by_id", Uuid(length=36), nullable=True),
        sa.Column("revoked_at", Ts(length=27), nullable=True),
        sa.Column("issued_with_id", Uuid(length=36), nullable=True),
        sa.CheckConstraint(
            "kind IN ('ACCESS','REFRESH','CHILD_VIEW')", name=op.f("ck_device_credentials_kind")
        ),
        sa.CheckConstraint(
            "issued_with_id IS NULL OR kind = 'ACCESS'",
            name=op.f("ck_device_credentials_issued_with_on_access"),
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_device_credentials_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_id"],
            ["device_credentials.id"],
            name=op.f("fk_device_credentials_replaced_by_id_device_credentials"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["issued_with_id"],
            ["device_credentials.id"],
            name=op.f("fk_device_credentials_issued_with_id_device_credentials"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_credentials")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_device_credentials_token_hash")),
    )
    op.create_index(
        "ix_device_credentials_device_id_kind_revoked_at",
        "device_credentials",
        ["device_id", "kind", "revoked_at"],
    )

    op.create_table(
        "device_status",
        sa.Column("device_id", Uuid(length=36), nullable=False),
        sa.Column("last_heartbeat_at", Ts(length=27), nullable=True),
        sa.Column("reported_state", sa.String(length=16), nullable=True),
        sa.Column("applied_effective_revision", sa.Integer(), nullable=True),
        sa.Column("reported_at", Ts(length=27), nullable=True),
        sa.CheckConstraint(
            "reported_state IN ('ACTIVE','LOCKED','QUOTA_LOCKED','SCHEDULE_LOCKED','IDLE')",
            name=op.f("ck_device_status_reported_state"),
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_device_status_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("device_id", name=op.f("pk_device_status")),
    )

    op.create_table(
        "device_daily_usage",
        sa.Column("device_id", Uuid(length=36), nullable=False),
        sa.Column("local_date", ogk.platform.db.types.LocalDateText(length=10), nullable=False),
        sa.Column("child_id", Uuid(length=36), nullable=False),
        sa.Column("used_sec", sa.Integer(), nullable=False),
        sa.Column("updated_at", Ts(length=27), nullable=False),
        sa.CheckConstraint(
            "used_sec BETWEEN 0 AND 86400", name=op.f("ck_device_daily_usage_used_sec")
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_device_daily_usage_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["child_id"],
            ["children.id"],
            name=op.f("fk_device_daily_usage_child_id_children"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("device_id", "local_date", name=op.f("pk_device_daily_usage")),
    )
    op.create_index(
        "ix_device_daily_usage_child_id_local_date",
        "device_daily_usage",
        ["child_id", "local_date"],
    )


# --------------------------------------------------------------------- rebuild helper
def _count(table: str) -> int:
    sql = f"SELECT count(*) FROM {table}"  # noqa: S608 - fixed table names of this revision
    return int(op.get_bind().exec_driver_sql(sql).scalar_one())


def _rebuild(
    table: str,
    *,
    triggers: tuple[str, ...],
    trigger_names: tuple[str, ...],
    index: tuple[str, list[str]],
    create: Callable[[str], None],
    insert_columns: str,
    select_columns: str,
) -> None:
    """Recreate ``table`` from a new definition, copying every row in its original order."""
    old = f"_{table}_before_0003_change"
    for name in trigger_names:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index(index[0], table_name=table)
    op.rename_table(table, old)
    create(table)
    op.execute(
        f"INSERT INTO {table} ({insert_columns}) SELECT {select_columns} FROM {old} ORDER BY rowid"  # noqa: S608 - fixed names
    )
    copied, original = _count(table), _count(old)
    if copied != original:  # pragma: no cover - defensive; the transaction is rolled back
        raise RuntimeError(f"0003: copied {copied} of {original} rows of {table}")
    op.drop_table(old)
    op.create_index(index[0], table, index[1])
    for ddl in triggers:
        op.execute(ddl)


# --------------------------------------------------------------------- upgrade / downgrade
def upgrade() -> None:
    _create_device_tables()
    _rebuild(
        "household_audit_records",
        triggers=HOUSEHOLD_TRIGGERS,
        trigger_names=HOUSEHOLD_TRIGGER_NAMES,
        index=HOUSEHOLD_INDEX,
        create=_create_household_0003,
        insert_columns=HOUSEHOLD_COMMON.format(actor="actor_type, actor_user_id, actor_device_id,")
        + ", hash_version",
        select_columns=HOUSEHOLD_COMMON.format(actor="'PARENT', actor_user_id, NULL,") + ", 1",
    )
    _rebuild(
        "security_events",
        triggers=SECURITY_TRIGGERS,
        trigger_names=SECURITY_TRIGGER_NAMES,
        index=SECURITY_INDEX,
        create=lambda name: _create_security_events(name, device_fk=True),
        insert_columns=SECURITY_COLUMNS,
        select_columns=SECURITY_COLUMNS,
    )


def downgrade() -> None:
    other = int(
        op.get_bind()
        .exec_driver_sql(
            "SELECT count(*) FROM household_audit_records"
            " WHERE actor_type <> 'PARENT' OR hash_version <> 1"
        )
        .scalar_one()
    )
    if other:
        raise RuntimeError(
            f"cannot downgrade 0003: household_audit_records holds {other} device, system or"
            " version-2 entries that revision 0002 cannot store or verify; nothing was changed."
            " Restore the backup taken before the update instead"
        )
    _rebuild(
        "security_events",
        triggers=SECURITY_TRIGGERS,
        trigger_names=SECURITY_TRIGGER_NAMES,
        index=SECURITY_INDEX,
        create=lambda name: _create_security_events(name, device_fk=False),
        insert_columns=SECURITY_COLUMNS,
        select_columns=SECURITY_COLUMNS,
    )
    _rebuild(
        "household_audit_records",
        triggers=HOUSEHOLD_TRIGGERS,
        trigger_names=HOUSEHOLD_TRIGGER_NAMES,
        index=HOUSEHOLD_INDEX,
        create=_create_household_0002,
        insert_columns=HOUSEHOLD_COMMON.format(actor="actor_user_id,"),
        select_columns=HOUSEHOLD_COMMON.format(actor="actor_user_id,"),
    )
    op.drop_index("ix_device_daily_usage_child_id_local_date", table_name="device_daily_usage")
    op.drop_table("device_daily_usage")
    op.drop_table("device_status")
    op.drop_index(
        "ix_device_credentials_device_id_kind_revoked_at", table_name="device_credentials"
    )
    op.drop_table("device_credentials")
    op.drop_index(
        "ix_enrollment_codes_parent_id_consumed_at_expires_at", table_name="enrollment_codes"
    )
    op.drop_table("enrollment_codes")
    op.drop_index("ix_devices_parent_id", table_name="devices")
    op.drop_index("ix_devices_child_id_status", table_name="devices")
    op.drop_index("uq_devices_fingerprint_hmac_active", table_name="devices")
    op.drop_table("devices")
