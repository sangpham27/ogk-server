"""0009 privacy: deletion requests, instructions, tombstones, the journal state, and the
ACTIVITY_DELETION_REQUESTED household audit action (T147).

Schema part of User Story 8 (data-model.md §3.10 and §3.6; research R-88):

- ``data_deletion_requests``: every activity-data deletion and child deletion a parent asks for,
  with its scope, the server-side status and the deletion-journal sequence. ``child_id`` has no
  foreign key: the request outlives a purged child and follows its own retention (FR-079a);
- ``device_deletion_instructions``: one row per device of the request, with the per-device
  status the parent reads; deleted with the request (CASCADE) and with the device;
- ``deletion_tombstones``: the deleted range of a child, independent of the request metadata
  (``SET NULL``) and without a foreign key on ``child_id`` (R-26), with the child-local date of
  the range's end and when that date's usage was cleared (R-90);
- ``deletion_journal_state``: one row, the highest deletion-journal sequence this database has
  applied (0 here; R-93);
- ``household_audit_records`` is rebuilt so its action CHECK accepts
  ``ACTIVITY_DELETION_REQUESTED`` (FR-126). Every row is copied in its original order with its
  stored hashes, so each household's chain is kept as it is; every constraint keeps its name,
  the index is re-created and both append-only triggers are re-created word for word (the 0008
  pattern).

Foreign keys during the rebuild (as 0005 and 0008): the migration engine keeps
``PRAGMA foreign_keys=ON`` and this revision sets no PRAGMA, so ``legacy_alter_table`` stays at
SQLite's default (off). No table has a foreign key that references ``household_audit_records``,
so renaming it rewrites no other table; its own foreign key (``parent_id`` → ``users``) is
created again with the new table. ``children`` is **not** rebuilt: with foreign keys on, dropping
it would cascade to devices, policies and usage (R-88). ``PRAGMA foreign_key_check`` and
``integrity_check`` are clean afterwards (T409).

The downgrade (local throwaway databases only; the VPS rolls back by restoring the backup)
refuses while any request, instruction or tombstone row or any ``ACTIVITY_DELETION_REQUESTED``
record exists: dropping a tombstone could bring deleted data back, and removing an audit record
would break its household's chain. Otherwise it drops the four tables and restores the exact
0008 household table.

The definitions are copied here rather than imported, so this revision stays a fixed snapshot.

Raw SQL justification (Constitution V): SQLite triggers cannot be expressed through SQLAlchemy
constructs, a rebuilt table loses its triggers, and the precondition checks read row counts.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-15 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import ogk.platform.db.types

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Uuid = ogk.platform.db.types.UuidText
Ts = ogk.platform.db.types.UtcDateTime
LocalDate = ogk.platform.db.types.LocalDateText

REQUESTS = "data_deletion_requests"
INSTRUCTIONS = "device_deletion_instructions"
TOMBSTONES = "deletion_tombstones"
JOURNAL = "deletion_journal_state"
HOUSEHOLD = "household_audit_records"


def _values(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


# ----------------------------------------------------------------------------- privacy tables
SCOPES = ("ACTIVITY", "CHILD")
SERVER_STATUSES = ("IN_PROGRESS", "COMPLETED")
INSTRUCTION_STATUSES = ("PENDING", "DELIVERED", "CONFIRMED", "UNCONFIRMABLE")
CLOSED = ("CONFIRMED", "UNCONFIRMABLE")

REQUEST_CHECKS = (
    ("scope", f"scope IN ({_values(SCOPES)})"),
    ("child_has_no_range", "scope <> 'CHILD' OR (range_start IS NULL AND range_end IS NULL)"),
    ("range", "range_start IS NULL OR (range_end IS NOT NULL AND range_start < range_end)"),
    ("server_status", f"server_status IN ({_values(SERVER_STATUSES)})"),
    (
        "server_completed_at",
        "(server_status = 'COMPLETED') = (server_completed_at IS NOT NULL)",
    ),
)
INSTRUCTION_CHECKS = (
    ("status", f"status IN ({_values(INSTRUCTION_STATUSES)})"),
    ("confirmed_at", "(status = 'CONFIRMED') = (confirmed_at IS NOT NULL)"),
    ("closed_at", f"(status IN ({_values(CLOSED)})) = (closed_at IS NOT NULL)"),
)
JOURNAL_CHECKS = (
    ("single_row", "id = 1"),
    ("applied_seq", "applied_seq >= 0"),
)


def _checks(table: str, checks: Sequence[tuple[str, str]]) -> list[sa.CheckConstraint]:
    return [sa.CheckConstraint(sql, name=op.f(f"ck_{table}_{name}")) for name, sql in checks]


def _create_privacy() -> None:
    op.create_table(
        REQUESTS,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("child_id", Uuid(length=36), nullable=False),
        sa.Column("range_start", Ts(length=27), nullable=True),
        sa.Column("range_end", Ts(length=27), nullable=True),
        sa.Column("requested_by_user_id", Uuid(length=36), nullable=True),
        sa.Column("idempotency_key", sa.String(length=36), nullable=True),
        sa.Column("request_hash", sa.LargeBinary(length=32), nullable=True),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("server_status", sa.Text(), nullable=False),
        sa.Column("server_completed_at", Ts(length=27), nullable=True),
        sa.Column("journal_seq", sa.Integer(), nullable=True),
        sa.Column("created_at", Ts(length=27), nullable=False),
        *_checks(REQUESTS, REQUEST_CHECKS),
        sa.ForeignKeyConstraint(
            ["requested_by_user_id"],
            ["users.id"],
            name=op.f("fk_data_deletion_requests_requested_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_data_deletion_requests")),
        sa.UniqueConstraint(
            "parent_id",
            "idempotency_key",
            name=op.f("uq_data_deletion_requests_parent_id_idempotency_key"),
        ),
    )
    op.create_index(
        "ix_data_deletion_requests_parent_id_child_id_created_at",
        REQUESTS,
        ["parent_id", "child_id", "created_at"],
    )
    op.create_index(
        "ix_data_deletion_requests_in_progress",
        REQUESTS,
        ["created_at"],
        sqlite_where=sa.text("server_status = 'IN_PROGRESS'"),
    )

    op.create_table(
        INSTRUCTIONS,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("deletion_request_id", Uuid(length=36), nullable=False),
        sa.Column("device_id", Uuid(length=36), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("delivered_at", Ts(length=27), nullable=True),
        sa.Column("confirmed_at", Ts(length=27), nullable=True),
        sa.Column("closed_at", Ts(length=27), nullable=True),
        *_checks(INSTRUCTIONS, INSTRUCTION_CHECKS),
        sa.ForeignKeyConstraint(
            ["deletion_request_id"],
            [f"{REQUESTS}.id"],
            name=op.f("fk_device_deletion_instructions_deletion_request_id_data_deletion_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_device_deletion_instructions_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_deletion_instructions")),
        sa.UniqueConstraint(
            "deletion_request_id",
            "device_id",
            name=op.f("uq_device_deletion_instructions_deletion_request_id_device_id"),
        ),
    )
    op.create_index(
        "ix_device_deletion_instructions_device_id_status",
        INSTRUCTIONS,
        ["device_id", "status"],
    )

    op.create_table(
        TOMBSTONES,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("deletion_request_id", Uuid(length=36), nullable=True),
        sa.Column("child_id", Uuid(length=36), nullable=False),
        sa.Column("range_start", Ts(length=27), nullable=True),
        sa.Column("range_end", Ts(length=27), nullable=False),
        sa.Column("end_local_date", LocalDate(), nullable=False),
        sa.Column("end_day_cleared_at", Ts(length=27), nullable=True),
        sa.Column("created_at", Ts(length=27), nullable=False),
        sa.ForeignKeyConstraint(
            ["deletion_request_id"],
            [f"{REQUESTS}.id"],
            name=op.f("fk_deletion_tombstones_deletion_request_id_data_deletion_requests"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_deletion_tombstones")),
        sa.UniqueConstraint(
            "deletion_request_id", name=op.f("uq_deletion_tombstones_deletion_request_id")
        ),
    )
    op.create_index(
        "ix_deletion_tombstones_child_id_range_end", TOMBSTONES, ["child_id", "range_end"]
    )
    op.create_index(
        "ix_deletion_tombstones_end_day_open",
        TOMBSTONES,
        ["end_local_date"],
        sqlite_where=sa.text("end_day_cleared_at IS NULL"),
    )

    op.create_table(
        JOURNAL,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("applied_seq", sa.Integer(), nullable=False),
        *_checks(JOURNAL, JOURNAL_CHECKS),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_deletion_journal_state")),
    )
    op.execute(f"INSERT INTO {JOURNAL} (id, applied_seq) VALUES (1, 0)")  # noqa: S608


PRIVACY_INDEXES = (
    (TOMBSTONES, "ix_deletion_tombstones_end_day_open"),
    (TOMBSTONES, "ix_deletion_tombstones_child_id_range_end"),
    (INSTRUCTIONS, "ix_device_deletion_instructions_device_id_status"),
    (REQUESTS, "ix_data_deletion_requests_in_progress"),
    (REQUESTS, "ix_data_deletion_requests_parent_id_child_id_created_at"),
)


# ----------------------------------------------------------------------------- household audit
# Copied verbatim from 0008 (from 0005, unchanged since).
HOUSEHOLD_TRIGGERS = (
    """CREATE TRIGGER household_audit_records_no_update BEFORE UPDATE ON household_audit_records
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only'); END""",
    """CREATE TRIGGER household_audit_records_no_delete BEFORE DELETE ON household_audit_records
    WHEN NOT EXISTS (SELECT 1 FROM users WHERE id = OLD.parent_id AND status = 'PURGING')
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only (delete only while purging)'); END""",
)
HOUSEHOLD_TRIGGER_NAMES = ("household_audit_records_no_update", "household_audit_records_no_delete")
HOUSEHOLD_INDEX = ("ix_household_audit_records_parent_id_occurred_at", ["parent_id", "occurred_at"])

HOUSEHOLD_ACTIONS_0008 = (
    "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED',"
    "'CHILD_DELETED','ENROLLMENT_CODE_ISSUED','DEVICE_ENROLLED','DEVICE_RENAMED',"
    "'DEVICE_REVOKED','DEVICE_REMOVED','COMMAND_ISSUED')"
)
HOUSEHOLD_ACTIONS_0009 = (
    "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED',"
    "'CHILD_DELETED','ENROLLMENT_CODE_ISSUED','DEVICE_ENROLLED','DEVICE_RENAMED',"
    "'DEVICE_REVOKED','DEVICE_REMOVED','COMMAND_ISSUED','ACTIVITY_DELETION_REQUESTED')"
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
    """The 0008 definition (constraints in the same order), with the given action CHECK."""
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
    old = f"_{HOUSEHOLD}_before_0009_change"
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
        raise RuntimeError(f"0009: copied {copied} of {original} rows of {HOUSEHOLD}")
    op.drop_table(old)
    op.create_index(HOUSEHOLD_INDEX[0], HOUSEHOLD, HOUSEHOLD_INDEX[1])
    for ddl in HOUSEHOLD_TRIGGERS:
        op.execute(ddl)


def upgrade() -> None:
    _create_privacy()
    _rebuild_household(HOUSEHOLD_ACTIONS_0009)


def downgrade() -> None:
    held = {
        table: _count(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed names
        for table in (REQUESTS, INSTRUCTIONS, TOMBSTONES)
    }
    requested = _count(
        f"SELECT count(*) FROM {HOUSEHOLD} WHERE action = 'ACTIVITY_DELETION_REQUESTED'"  # noqa: S608
    )
    if any(held.values()) or requested:
        rows = ", ".join(f"{table} {count}" for table, count in held.items())
        raise RuntimeError(
            f"0009: privacy data exists ({rows}; ACTIVITY_DELETION_REQUESTED records {requested})."
            " Dropping a tombstone could bring deleted data back and deleting an audit record"
            " breaks its chain. Restore the pre-update backup instead."
        )
    for table, name in PRIVACY_INDEXES:
        op.drop_index(name, table_name=table)
    op.drop_table(JOURNAL)
    op.drop_table(TOMBSTONES)
    op.drop_table(INSTRUCTIONS)
    op.drop_table(REQUESTS)
    _rebuild_household(HOUSEHOLD_ACTIONS_0008)
