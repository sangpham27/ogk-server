"""0010 child requests: the requests table, the grant link on remote_commands, and the
CHILD_REQUEST_APPROVED / CHILD_REQUEST_REJECTED household audit actions (T431).

Schema part of User Story 10 (data-model.md §3.8 and §3.7; research R-98):

- ``child_requests``: a child's request for more time or report of a blocked website, from the
  child view of one device. The child is referenced with the household (composite foreign key,
  CASCADE), the originating device with CASCADE, the deciding parent with SET NULL. CHECKs: the
  type, the status, a domain exactly for ``BLOCKED_SITE``, a decision time exactly when not
  pending, a decider only on a parent's decision, and a note (1 - 200 characters) only on a
  parent's decision. A partial unique index keeps ``(device_id, idempotency_key)`` unique where a
  key was sent (R-31); partial indexes serve the pending cap and the expiry job. There is no
  ``version`` column: decisions use a conditional transition (analysis L4);
- ``remote_commands.child_request_id``: the approved request a grant came from. It is added with
  ``ALTER TABLE … ADD COLUMN`` (no rebuild of ``remote_commands``: its rows, foreign keys,
  partial indexes and the supersession self-reference stay untouched). SQLite accepts a
  ``REFERENCES`` clause there when the default is NULL, and a CHECK (every existing row is NULL,
  so it holds); it refuses ``UNIQUE``, so one grant per request is a **partial unique index**
  ``WHERE child_request_id IS NOT NULL``. The CHECK is one-directional (a link only on a
  ``CHILD_REQUEST`` ``GRANT_EXTRA_TIME``): a deleted request leaves its grant with a NULL link;
- ``household_audit_records`` is rebuilt so its action CHECK accepts ``CHILD_REQUEST_APPROVED``
  and ``CHILD_REQUEST_REJECTED`` (FR-135), with the 0009 pattern: every row copied in its
  original order with its stored hashes, every constraint keeps its name, the index and both
  append-only triggers re-created word for word.

Foreign keys during the rebuild (as 0005, 0008 and 0009): the migration engine keeps
``PRAGMA foreign_keys=ON`` and this revision sets no PRAGMA. No table references
``household_audit_records``, so renaming it rewrites no other table.

The downgrade (local throwaway databases only; the VPS rolls back by restoring the backup)
refuses while any request row, any non-null ``child_request_id`` or any record with either new
action exists (removing an audit record would break its household's chain). Otherwise it drops
the unique index, the column (``DROP COLUMN``, SQLite 3.35 or later), the request table and its
indexes, and restores the exact 0009 household table.

The definitions are copied here rather than imported, so this revision stays a fixed snapshot.

Raw SQL justification (Constitution V): SQLite's ``ADD COLUMN`` with a named foreign key and
CHECK, and ``DROP COLUMN``, are not expressed through Alembic operations without a table
rebuild; SQLite triggers cannot be expressed through SQLAlchemy constructs, a rebuilt table loses
its triggers, and the precondition checks read row counts.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-17 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import ogk.platform.db.types

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Uuid = ogk.platform.db.types.UuidText
Ts = ogk.platform.db.types.UtcDateTime

REQUESTS = "child_requests"
COMMANDS = "remote_commands"
HOUSEHOLD = "household_audit_records"


def _values(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _count(sql: str) -> int:
    return int(op.get_bind().exec_driver_sql(sql).scalar_one())


# ----------------------------------------------------------------------------- child_requests
TYPES = ("ADDITIONAL_TIME", "BLOCKED_SITE")
STATUSES = ("PENDING", "APPROVED", "REJECTED", "EXPIRED")
DECIDED_BY_PARENT = ("APPROVED", "REJECTED")

REQUEST_CHECKS = (
    ("type", f"type IN ({_values(TYPES)})"),
    (
        "domain",
        "(type = 'BLOCKED_SITE' AND domain IS NOT NULL)"
        " OR (type = 'ADDITIONAL_TIME' AND domain IS NULL)",
    ),
    ("status", f"status IN ({_values(STATUSES)})"),
    ("decided_at", "(status = 'PENDING') = (decided_at IS NULL)"),
    (
        "decided_by_user_id",
        f"decided_by_user_id IS NULL OR status IN ({_values(DECIDED_BY_PARENT)})",
    ),
    (
        "decision_note",
        f"decision_note IS NULL OR (status IN ({_values(DECIDED_BY_PARENT)})"
        " AND length(decision_note) BETWEEN 1 AND 200)",
    ),
)
PENDING = "status = 'PENDING'"
REQUEST_INDEXES = (  # name, columns, partial predicate, unique
    (
        "uq_child_requests_device_id_idempotency_key",
        ["device_id", "idempotency_key"],
        "idempotency_key IS NOT NULL",
        True,
    ),
    ("ix_child_requests_child_id_created_at", ["child_id", "created_at"], None, False),
    (
        "ix_child_requests_parent_id_status_created_at",
        ["parent_id", "status", "created_at"],
        None,
        False,
    ),
    ("ix_child_requests_pending_cap", ["device_id", "type"], PENDING, False),
    ("ix_child_requests_pending", ["created_at"], PENDING, False),
)


def _create_requests() -> None:
    op.create_table(
        REQUESTS,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("child_id", Uuid(length=36), nullable=False),
        sa.Column("device_id", Uuid(length=36), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("domain", sa.String(length=253), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", Ts(length=27), nullable=False),
        sa.Column("decided_by_user_id", Uuid(length=36), nullable=True),
        sa.Column("decided_at", Ts(length=27), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=36), nullable=True),
        sa.Column("request_hash", sa.LargeBinary(length=32), nullable=True),
        *[sa.CheckConstraint(sql, name=op.f(f"ck_{REQUESTS}_{n}")) for n, sql in REQUEST_CHECKS],
        sa.ForeignKeyConstraint(
            ["child_id", "parent_id"],
            ["children.id", "children.parent_id"],
            name=op.f("fk_child_requests_child_id_children"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_child_requests_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_user_id"],
            ["users.id"],
            name=op.f("fk_child_requests_decided_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_child_requests")),
    )
    for name, columns, where, unique in REQUEST_INDEXES:
        op.create_index(
            name,
            REQUESTS,
            columns,
            unique=unique,
            sqlite_where=sa.text(where) if where else None,
        )


# ----------------------------------------------------------------------------- the grant link
LINK_INDEX = "uq_remote_commands_child_request_id"
ADD_LINK = (
    f"ALTER TABLE {COMMANDS} ADD COLUMN child_request_id VARCHAR(36)"
    " CONSTRAINT fk_remote_commands_child_request_id_child_requests"
    f" REFERENCES {REQUESTS} (id) ON DELETE SET NULL"
    " CONSTRAINT ck_remote_commands_child_request CHECK (child_request_id IS NULL"
    " OR (origin = 'CHILD_REQUEST' AND type = 'GRANT_EXTRA_TIME'))"
)
ADD_LINK_INDEX = (
    f"CREATE UNIQUE INDEX {LINK_INDEX} ON {COMMANDS} (child_request_id)"
    " WHERE child_request_id IS NOT NULL"
)


# ----------------------------------------------------------------------------- household audit
# Copied verbatim from 0009 (from 0005, unchanged since).
HOUSEHOLD_TRIGGERS = (
    """CREATE TRIGGER household_audit_records_no_update BEFORE UPDATE ON household_audit_records
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only'); END""",
    """CREATE TRIGGER household_audit_records_no_delete BEFORE DELETE ON household_audit_records
    WHEN NOT EXISTS (SELECT 1 FROM users WHERE id = OLD.parent_id AND status = 'PURGING')
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only (delete only while purging)'); END""",
)
HOUSEHOLD_TRIGGER_NAMES = ("household_audit_records_no_update", "household_audit_records_no_delete")
HOUSEHOLD_INDEX = ("ix_household_audit_records_parent_id_occurred_at", ["parent_id", "occurred_at"])

HOUSEHOLD_ACTIONS_0009 = (
    "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED',"
    "'CHILD_DELETED','ENROLLMENT_CODE_ISSUED','DEVICE_ENROLLED','DEVICE_RENAMED',"
    "'DEVICE_REVOKED','DEVICE_REMOVED','COMMAND_ISSUED','ACTIVITY_DELETION_REQUESTED')"
)
HOUSEHOLD_ACTIONS_0010 = (
    "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED',"
    "'CHILD_DELETED','ENROLLMENT_CODE_ISSUED','DEVICE_ENROLLED','DEVICE_RENAMED',"
    "'DEVICE_REVOKED','DEVICE_REMOVED','COMMAND_ISSUED','ACTIVITY_DELETION_REQUESTED',"
    "'CHILD_REQUEST_APPROVED','CHILD_REQUEST_REJECTED')"
)
NEW_ACTIONS = ("CHILD_REQUEST_APPROVED", "CHILD_REQUEST_REJECTED")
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


def _create_household(actions: str) -> None:
    """The 0009 definition (constraints in the same order), with the given action CHECK."""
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
    old = f"_{HOUSEHOLD}_before_0010_change"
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
        raise RuntimeError(f"0010: copied {copied} of {original} rows of {HOUSEHOLD}")
    op.drop_table(old)
    op.create_index(HOUSEHOLD_INDEX[0], HOUSEHOLD, HOUSEHOLD_INDEX[1])
    for ddl in HOUSEHOLD_TRIGGERS:
        op.execute(ddl)


# ----------------------------------------------------------------------------- upgrade, downgrade
def upgrade() -> None:
    _create_requests()
    op.execute(ADD_LINK)
    op.execute(ADD_LINK_INDEX)
    _rebuild_household(HOUSEHOLD_ACTIONS_0010)


def downgrade() -> None:
    requests = _count(f"SELECT count(*) FROM {REQUESTS}")  # noqa: S608 - fixed names
    linked = _count(
        f"SELECT count(*) FROM {COMMANDS} WHERE child_request_id IS NOT NULL"  # noqa: S608
    )
    decided = _count(
        f"SELECT count(*) FROM {HOUSEHOLD} WHERE action IN ({_values(NEW_ACTIONS)})"  # noqa: S608
    )
    if requests or linked or decided:
        raise RuntimeError(
            f"0010: child request data exists ({REQUESTS} {requests}; linked grants {linked};"
            f" CHILD_REQUEST_APPROVED / CHILD_REQUEST_REJECTED records {decided}). Deleting an"
            " audit record breaks its chain. Restore the pre-update backup instead."
        )
    op.execute(f"DROP INDEX {LINK_INDEX}")
    op.execute(f"ALTER TABLE {COMMANDS} DROP COLUMN child_request_id")
    for name, *_ in reversed(REQUEST_INDEXES):
        op.drop_index(name, table_name=REQUESTS)
    op.drop_table(REQUESTS)
    _rebuild_household(HOUSEHOLD_ACTIONS_0009)
