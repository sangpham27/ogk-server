"""0011 blocked-app requests: a child may report a blocked application, not only a website
(NT3 of the assignment; Contract Pack v1.10.0 ``BLOCKED_APP``).

``child_requests`` gains ``executable`` (the reported program's file name, lower-case, ending in
``.exe``, no path, 1 - 128 characters, the FR-101 application-name rule) and a third type. Its
CHECKs change:

- ``type`` accepts ``ADDITIONAL_TIME``, ``BLOCKED_SITE`` and ``BLOCKED_APP``;
- ``domain`` is present exactly for ``BLOCKED_SITE`` (unchanged meaning);
- ``executable`` is present exactly for ``BLOCKED_APP`` (new).

SQLite cannot alter a CHECK, so the table is rebuilt: a new table with the 0011 definition, every
row copied with its values (``executable`` NULL), the old table dropped, the new one renamed and
the five indexes re-created with their names. ``remote_commands.child_request_id`` references
``child_requests``; the migration engine keeps ``PRAGMA foreign_keys=ON`` and this revision sets
no PRAGMA, so dropping the old table applies that link's ``ON DELETE SET NULL``. The links are
therefore saved first and written back once the new table carries the same request ids, and
``foreign_key_check`` is clean afterwards. The table is dropped before the rename (with
``legacy_alter_table`` off, renaming the *old* table would rewrite the reference in
``remote_commands`` to the old name).

The downgrade (local throwaway databases only; the VPS rolls back by restoring the backup)
refuses while any ``BLOCKED_APP`` request exists; otherwise it rebuilds the exact 0010 table the
same way.

The definitions are copied here rather than imported, so this revision stays a fixed snapshot.

Raw SQL justification (Constitution V): saving and restoring the grant links and the
precondition count are plain row statements around the rebuild.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-19 18:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import ogk.platform.db.types

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Uuid = ogk.platform.db.types.UuidText
Ts = ogk.platform.db.types.UtcDateTime

REQUESTS = "child_requests"
NEW = "child_requests_0011"
COMMANDS = "remote_commands"
LINKS = "_ogk_0011_grant_links"


def _values(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _count(sql: str) -> int:
    return int(op.get_bind().exec_driver_sql(sql).scalar_one())


STATUSES = ("PENDING", "APPROVED", "REJECTED", "EXPIRED")
DECIDED_BY_PARENT = ("APPROVED", "REJECTED")
COMMON_CHECKS = (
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
CHECKS_0010 = (
    ("type", f"type IN ({_values(('ADDITIONAL_TIME', 'BLOCKED_SITE'))})"),
    (
        "domain",
        "(type = 'BLOCKED_SITE' AND domain IS NOT NULL)"
        " OR (type = 'ADDITIONAL_TIME' AND domain IS NULL)",
    ),
    *COMMON_CHECKS,
)
CHECKS_0011 = (
    ("type", f"type IN ({_values(('ADDITIONAL_TIME', 'BLOCKED_SITE', 'BLOCKED_APP'))})"),
    ("domain", "(type = 'BLOCKED_SITE') = (domain IS NOT NULL)"),
    (
        "executable",
        "(type = 'BLOCKED_APP') = (executable IS NOT NULL) AND (executable IS NULL"
        " OR length(executable) BETWEEN 1 AND 128)",
    ),
    *COMMON_CHECKS,
)
PENDING = "status = 'PENDING'"
REQUEST_INDEXES = (  # name, columns, partial predicate, unique (as 0010)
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
COLUMNS_0010 = (
    "id",
    "parent_id",
    "child_id",
    "device_id",
    "type",
    "domain",
    "status",
    "created_at",
    "decided_by_user_id",
    "decided_at",
    "decision_note",
    "idempotency_key",
    "request_hash",
)


def _create(name: str, checks: Sequence[tuple[str, str]], *, executable: bool) -> None:
    """The request table under ``name``; constraint names are those of ``child_requests``."""
    extra = [sa.Column("executable", sa.String(length=128), nullable=True)] if executable else []
    op.create_table(
        name,
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("child_id", Uuid(length=36), nullable=False),
        sa.Column("device_id", Uuid(length=36), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("domain", sa.String(length=253), nullable=True),
        *extra,
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", Ts(length=27), nullable=False),
        sa.Column("decided_by_user_id", Uuid(length=36), nullable=True),
        sa.Column("decided_at", Ts(length=27), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=36), nullable=True),
        sa.Column("request_hash", sa.LargeBinary(length=32), nullable=True),
        *[sa.CheckConstraint(sql, name=op.f(f"ck_{REQUESTS}_{n}")) for n, sql in checks],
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


def _rebuild(checks: Sequence[tuple[str, str]], *, executable: bool) -> None:
    cols = ", ".join(COLUMNS_0010)
    op.execute(
        f"CREATE TEMP TABLE {LINKS} AS SELECT id, child_request_id FROM {COMMANDS}"  # noqa: S608
        " WHERE child_request_id IS NOT NULL"
    )
    _create(NEW, checks, executable=executable)
    op.execute(f"INSERT INTO {NEW} ({cols}) SELECT {cols} FROM {REQUESTS}")  # noqa: S608
    op.drop_table(REQUESTS)  # its indexes go with it; links are SET NULL (saved above)
    op.rename_table(NEW, REQUESTS)
    for name, columns, where, unique in REQUEST_INDEXES:
        op.create_index(
            name, REQUESTS, columns, unique=unique, sqlite_where=sa.text(where) if where else None
        )
    op.execute(
        f"UPDATE {COMMANDS} SET child_request_id = (SELECT l.child_request_id FROM {LINKS} l"  # noqa: S608
        f" WHERE l.id = {COMMANDS}.id) WHERE id IN (SELECT id FROM {LINKS})"
    )
    op.execute(f"DROP TABLE {LINKS}")


def upgrade() -> None:
    _rebuild(CHECKS_0011, executable=True)


def downgrade() -> None:
    reported = _count(f"SELECT count(*) FROM {REQUESTS} WHERE type = 'BLOCKED_APP'")  # noqa: S608
    if reported:
        raise RuntimeError(
            f"0011: {reported} BLOCKED_APP request(s) exist and 0010 cannot hold them."
            " Restore the pre-update backup instead."
        )
    _rebuild(CHECKS_0010, executable=False)
