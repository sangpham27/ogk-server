"""0008 commands: remote commands and the COMMAND_ISSUED household audit action (T161).

Schema part of User Story 6 (data-model.md §3.7; research R-69, R-75):

- ``remote_commands`` holds every command a parent issues, with its per-device ``seq``, its
  status, the step times, the agent's failure code (contract codes only) and, for ``EXPIRED``
  and ``SUPERSEDED``, what closed it (``closed_origin``). The CHECKs encode the contract's
  vocabulary and the state rules that a single row can express. ``child_request_id`` is added
  by User Story 10's migration;
- ``household_audit_records`` is rebuilt so its action CHECK accepts ``COMMAND_ISSUED``. Every
  row is copied in its original order with its stored hashes, so each household's chain is
  kept as it is; every constraint keeps its name, the index is re-created and both append-only
  triggers are re-created word for word (the 0004 / 0005 pattern).

Foreign keys during the rebuild (as 0005): the migration engine keeps ``PRAGMA foreign_keys=ON``
and this revision sets no PRAGMA, so ``legacy_alter_table`` stays at SQLite's default (off). No
table has a foreign key that references ``household_audit_records``, so renaming it rewrites no
other table; its own foreign key (``parent_id`` → ``users``) is created again with the new
table. ``PRAGMA foreign_key_check`` and ``integrity_check`` are clean afterwards (T370).

The downgrade (local throwaway databases only; the VPS rolls back by restoring the backup) drops
``remote_commands`` and restores the exact 0007 table, and refuses while a ``COMMAND_ISSUED``
record exists: removing an audit record would break its household's chain.

The definitions are copied here rather than imported, so this revision stays a fixed snapshot.

Raw SQL justification (Constitution V): SQLite triggers cannot be expressed through SQLAlchemy
constructs, a rebuilt table loses its triggers, and the precondition checks read row counts.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-13 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import ogk.platform.db.types

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Uuid = ogk.platform.db.types.UuidText
Ts = ogk.platform.db.types.UtcDateTime

COMMANDS = "remote_commands"
HOUSEHOLD = "household_audit_records"


def _values(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


# ----------------------------------------------------------------------------- remote_commands
TYPES = ("LOCK", "UNLOCK", "GRANT_EXTRA_TIME")
OPEN = ("PENDING", "DELIVERED", "ACKNOWLEDGED")
STATUSES = (*OPEN, "EXECUTED", "FAILED", "EXPIRED", "SUPERSEDED")
ORIGINS = ("PARENT", "CHILD_REQUEST")
FAILURE_CODES = ("EXPIRED_ON_DEVICE", "SUPERSEDED_ON_DEVICE", "ENFORCEMENT_ERROR", "NOT_APPLICABLE")
CLOSED_ORIGINS = ("SUPERSEDED", "EXPIRY", "DEVICE_REVOKED", "DEVICE_REMOVED")
OPEN_PREDICATE = f"status IN ({_values(OPEN)})"

COMMAND_CHECKS = (
    ("type", f"type IN ({_values(TYPES)})"),
    (
        "grant_minutes",
        "(type = 'GRANT_EXTRA_TIME' AND coalesce(grant_minutes, 0) = 15)"
        " OR (type <> 'GRANT_EXTRA_TIME' AND grant_minutes IS NULL)",
    ),
    ("status", f"status IN ({_values(STATUSES)})"),
    ("origin", f"origin IN ({_values(ORIGINS)})"),
    ("expires_after_created", "expires_at > created_at"),
    ("completed_at", f"(completed_at IS NULL) = ({OPEN_PREDICATE})"),
    ("failure_code_value", f"failure_code IS NULL OR failure_code IN ({_values(FAILURE_CODES)})"),
    ("failure_code", "(failure_code IS NOT NULL) = (status = 'FAILED')"),
    (
        "closed_origin_value",
        f"closed_origin IS NULL OR closed_origin IN ({_values(CLOSED_ORIGINS)})",
    ),
    ("closed_origin", "(closed_origin IS NOT NULL) = (status IN ('EXPIRED', 'SUPERSEDED'))"),
    ("superseded_origin", "(closed_origin = 'SUPERSEDED') = (status = 'SUPERSEDED')"),
)


def _create_commands() -> None:
    op.create_table(
        COMMANDS,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("device_id", Uuid(length=36), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("grant_minutes", sa.Integer(), nullable=True),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("issued_by_user_id", Uuid(length=36), nullable=True),
        sa.Column("idempotency_key", sa.String(length=36), nullable=True),
        sa.Column("request_hash", sa.LargeBinary(length=32), nullable=True),
        sa.Column("created_at", Ts(length=27), nullable=False),
        sa.Column("expires_at", Ts(length=27), nullable=False),
        sa.Column("delivered_at", Ts(length=27), nullable=True),
        sa.Column("acknowledged_at", Ts(length=27), nullable=True),
        sa.Column("completed_at", Ts(length=27), nullable=True),
        sa.Column("failure_code", sa.Text(), nullable=True),
        sa.Column("closed_origin", sa.Text(), nullable=True),
        sa.Column("superseded_by_id", Uuid(length=36), nullable=True),
        *(
            sa.CheckConstraint(sql, name=op.f(f"ck_{COMMANDS}_{name}"))
            for name, sql in COMMAND_CHECKS
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_remote_commands_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["issued_by_user_id"],
            ["users.id"],
            name=op.f("fk_remote_commands_issued_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["superseded_by_id"],
            ["remote_commands.id"],
            name=op.f("fk_remote_commands_superseded_by_id_remote_commands"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_remote_commands")),
        sa.UniqueConstraint("device_id", "seq", name=op.f("uq_remote_commands_device_id_seq")),
        sa.UniqueConstraint(
            "issued_by_user_id",
            "idempotency_key",
            name=op.f("uq_remote_commands_issued_by_user_id_idempotency_key"),
        ),
    )
    op.create_index(
        "ix_remote_commands_open",
        COMMANDS,
        ["device_id", "seq"],
        sqlite_where=sa.text(OPEN_PREDICATE),
    )
    op.create_index(
        "ix_remote_commands_open_expiry",
        COMMANDS,
        ["expires_at"],
        sqlite_where=sa.text(OPEN_PREDICATE),
    )
    op.create_index("ix_remote_commands_completed_at", COMMANDS, ["completed_at"])
    op.create_index(
        "ix_remote_commands_device_id_created_at", COMMANDS, ["device_id", "created_at"]
    )


# ----------------------------------------------------------------------------- household audit
# Copied verbatim from 0005 (unchanged by 0006 and 0007).
HOUSEHOLD_TRIGGERS = (
    """CREATE TRIGGER household_audit_records_no_update BEFORE UPDATE ON household_audit_records
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only'); END""",
    """CREATE TRIGGER household_audit_records_no_delete BEFORE DELETE ON household_audit_records
    WHEN NOT EXISTS (SELECT 1 FROM users WHERE id = OLD.parent_id AND status = 'PURGING')
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only (delete only while purging)'); END""",
)
HOUSEHOLD_TRIGGER_NAMES = ("household_audit_records_no_update", "household_audit_records_no_delete")
HOUSEHOLD_INDEX = ("ix_household_audit_records_parent_id_occurred_at", ["parent_id", "occurred_at"])

HOUSEHOLD_ACTIONS_0007 = (
    "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED',"
    "'CHILD_DELETED','ENROLLMENT_CODE_ISSUED','DEVICE_ENROLLED','DEVICE_RENAMED',"
    "'DEVICE_REVOKED','DEVICE_REMOVED')"
)
HOUSEHOLD_ACTIONS_0008 = (
    "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED',"
    "'CHILD_DELETED','ENROLLMENT_CODE_ISSUED','DEVICE_ENROLLED','DEVICE_RENAMED',"
    "'DEVICE_REVOKED','DEVICE_REMOVED','COMMAND_ISSUED')"
)
HOUSEHOLD_ACTOR_IDENTITY = (
    "(actor_type = 'PARENT' AND actor_user_id IS NOT NULL AND actor_device_id IS NULL)"
    " OR (actor_type = 'DEVICE' AND actor_device_id IS NOT NULL AND actor_user_id IS NULL)"
    " OR (actor_type = 'SYSTEM' AND actor_user_id IS NULL AND actor_device_id IS NULL)"
)
REFRESH_REUSE = (
    "actor_type = 'DEVICE' AND action = 'DEVICE_REVOKED' AND coalesce(origin, '') = 'refresh-reuse'"
)
HOUSEHOLD_ORIGIN = (
    "(hash_version <> 3 AND origin IS NULL) OR (hash_version = 3 AND ("
    "(actor_type = 'SYSTEM' AND origin IS NOT NULL AND origin <> 'refresh-reuse'"
    " AND source_ip_enc IS NULL)"
    " OR (actor_type <> 'SYSTEM' AND origin IS NULL)"
    f" OR ({REFRESH_REUSE})))"
)
HOUSEHOLD_SOURCE_IP = (
    f"source_ip_enc IS NOT NULL OR actor_type = 'SYSTEM' OR (hash_version = 3 AND {REFRESH_REUSE})"
)
ORIGIN_RUN_AT = "(origin IS NULL) = (origin_run_at IS NULL)"
HOUSEHOLD_COLUMNS = (
    "id, parent_id, seq, action, target_type, target_id, actor_type, actor_user_id,"
    " actor_device_id, occurred_at, source_ip_enc, origin, origin_run_at, previous_value,"
    " new_value, prev_hash, record_hash, hash_version"
)


def _count(sql: str) -> int:
    return int(op.get_bind().exec_driver_sql(sql).scalar_one())


def _create_household(actions: str) -> None:
    """The 0005 definition (constraints in the same order), with the given action CHECK."""
    op.create_table(
        HOUSEHOLD,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", Uuid(length=36), nullable=False),
        sa.Column("actor_type", sa.String(length=16), nullable=False),
        sa.Column("actor_user_id", Uuid(length=36), nullable=True),
        sa.Column("actor_device_id", Uuid(length=36), nullable=True),
        sa.Column("occurred_at", Ts(length=27), nullable=False),
        sa.Column("source_ip_enc", sa.LargeBinary(), nullable=True),
        sa.Column("origin", sa.String(length=64), nullable=True),
        sa.Column("origin_run_at", Ts(length=27), nullable=True),
        sa.Column("previous_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("prev_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("record_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("hash_version", sa.Integer(), nullable=False),
        sa.CheckConstraint(actions, name=op.f("ck_household_audit_records_action")),
        sa.CheckConstraint(
            "target_type IN ('PARENT_ACCOUNT','CHILD','DEVICE','ENROLLMENT_CODE')",
            name=op.f("ck_household_audit_records_target_type"),
        ),
        sa.CheckConstraint(
            "actor_type IN ('PARENT','DEVICE','SYSTEM')",
            name=op.f("ck_household_audit_records_actor_type"),
        ),
        sa.CheckConstraint(
            HOUSEHOLD_ACTOR_IDENTITY, name=op.f("ck_household_audit_records_actor_identity")
        ),
        sa.CheckConstraint(
            HOUSEHOLD_SOURCE_IP, name=op.f("ck_household_audit_records_actor_has_source_ip")
        ),
        sa.CheckConstraint(
            "hash_version IN (1, 2, 3)", name=op.f("ck_household_audit_records_hash_version")
        ),
        sa.CheckConstraint(
            "hash_version IN (2, 3) OR actor_type = 'PARENT'",
            name=op.f("ck_household_audit_records_hash_version_1_is_parent"),
        ),
        sa.CheckConstraint(HOUSEHOLD_ORIGIN, name=op.f("ck_household_audit_records_origin")),
        sa.CheckConstraint(ORIGIN_RUN_AT, name=op.f("ck_household_audit_records_origin_run_at")),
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


def _rebuild_household(actions: str) -> None:
    """Recreate the table with ``actions``, copying every row in its original order."""
    old = f"_{HOUSEHOLD}_before_0008_change"
    for name in HOUSEHOLD_TRIGGER_NAMES:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index(HOUSEHOLD_INDEX[0], table_name=HOUSEHOLD)
    op.rename_table(HOUSEHOLD, old)
    _create_household(actions)
    op.execute(
        f"INSERT INTO {HOUSEHOLD} ({HOUSEHOLD_COLUMNS})"  # noqa: S608 - fixed names
        f" SELECT {HOUSEHOLD_COLUMNS} FROM {old} ORDER BY rowid"
    )
    copied = _count(f"SELECT count(*) FROM {HOUSEHOLD}")  # noqa: S608 - fixed names
    original = _count(f"SELECT count(*) FROM {old}")  # noqa: S608 - fixed names
    if copied != original:  # pragma: no cover - defensive; the transaction is rolled back
        raise RuntimeError(f"0008: copied {copied} of {original} rows of {HOUSEHOLD}")
    op.drop_table(old)
    op.create_index(HOUSEHOLD_INDEX[0], HOUSEHOLD, HOUSEHOLD_INDEX[1])
    for ddl in HOUSEHOLD_TRIGGERS:
        op.execute(ddl)


def upgrade() -> None:
    _create_commands()
    _rebuild_household(HOUSEHOLD_ACTIONS_0008)


def downgrade() -> None:
    issued = _count(f"SELECT count(*) FROM {HOUSEHOLD} WHERE action = 'COMMAND_ISSUED'")  # noqa: S608
    if issued:
        raise RuntimeError(
            f"0008: {issued} COMMAND_ISSUED record(s) in {HOUSEHOLD}; 0007 cannot hold them and"
            " deleting an audit record breaks its chain. Restore the pre-update backup instead."
        )
    for name in (
        "ix_remote_commands_device_id_created_at",
        "ix_remote_commands_completed_at",
        "ix_remote_commands_open_expiry",
        "ix_remote_commands_open",
    ):
        op.drop_index(name, table_name=COMMANDS)
    op.drop_table(COMMANDS)
    _rebuild_household(HOUSEHOLD_ACTIONS_0007)
