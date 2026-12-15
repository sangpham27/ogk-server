"""Migration ``0009_privacy`` (tasks T409, T147; data-model.md §3.10 and §3.6; research R-88).

On throwaway databases only (the VPS never downgrades; it rolls back by restoring a backup):

- from 0008 the upgrade creates ``data_deletion_requests``, ``device_deletion_instructions``,
  ``deletion_tombstones`` and ``deletion_journal_state`` with exactly the columns, CHECKs,
  foreign keys, unique keys and indexes of data-model.md, and one journal-state row (1, 0);
- the CHECKs refuse an unknown scope or status, a ``CHILD`` request with a range, a range whose
  start is not before its end, ``COMPLETED`` without its time (and the reverse), ``CONFIRMED``
  without ``confirmed_at`` (and the reverse), a closed instruction without ``closed_at`` (and an
  open one with it), and a second journal-state row;
- ``household_audit_records`` is rebuilt so its action CHECK accepts
  ``ACTIVITY_DELETION_REQUESTED``: every row keeps every value and its order, each household's
  hash chain still verifies, every constraint name is kept and both append-only triggers are
  re-created; no table references it, 0009 sets no PRAGMA, and ``foreign_key_check`` and
  ``integrity_check`` are clean after the upgrade and the downgrade;
- ``policy_audit_records`` is untouched;
- a second upgrade is a no-op; the downgrade to 0008 on a database without privacy rows drops
  the new tables and restores the exact 0008 household table; it refuses, changing nothing,
  while a request, instruction or tombstone row or an ``ACTIVITY_DELETION_REQUESTED`` record
  exists (dropping a tombstone could bring deleted data back; removing an audit record would
  break its chain);
- like the earlier revisions, the migration imports nothing from ``ogk`` but the column types.

The red run (before T147) failed on ``migrate(path, "0009")`` alone, so it never executed 0009.
"""

from __future__ import annotations

import ast
import datetime as dt
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest

from ogk.platform.config import Settings
from ogk.platform.security.cipher import FieldCipher
from tests._support.db import downgrade, migrate
from tests.integration.platform.test_migration_0003 import (
    ISO,
    T0,
    connect,
    revision,
    schema_objects,
    security_rows,
    table_sql,
    verify_all_chains,
)
from tests.integration.platform.test_migration_0008 import (
    HOUSEHOLD,
    POLICY_AUDIT,
    a_parent_and_device,
    append_record,
    at_0007,
    check_names,
    cipher,
    clean_database,
    household_values,
    referencing_household,
    triggers,
)

__all__ = ["at_0007", "cipher"]  # fixtures shared with the 0008 tests

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-079", "FR-080", "FR-081", "FR-082", "FR-126", "FR-128", "FR-129"),
]

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "migrations" / "versions" / "0009_privacy.py"
REQUESTS = "data_deletion_requests"
INSTRUCTIONS = "device_deletion_instructions"
TOMBSTONES = "deletion_tombstones"
JOURNAL = "deletion_journal_state"
PRIVACY_TABLES = (REQUESTS, INSTRUCTIONS, TOMBSTONES)

# data-model.md §3.10 and §3.6: column -> (declared type, NOT NULL).
REQUEST_COLUMNS = {
    "id": ("VARCHAR(36)", True),
    "parent_id": ("VARCHAR(36)", True),
    "child_id": ("VARCHAR(36)", True),
    "range_start": ("VARCHAR(27)", False),
    "range_end": ("VARCHAR(27)", False),
    "requested_by_user_id": ("VARCHAR(36)", False),
    "idempotency_key": ("VARCHAR(36)", False),
    "request_hash": ("BLOB", False),
    "scope": ("TEXT", True),
    "server_status": ("TEXT", True),
    "server_completed_at": ("VARCHAR(27)", False),
    "journal_seq": ("INTEGER", False),
    "created_at": ("VARCHAR(27)", True),
}
INSTRUCTION_COLUMNS = {
    "id": ("VARCHAR(36)", True),
    "deletion_request_id": ("VARCHAR(36)", True),
    "device_id": ("VARCHAR(36)", True),
    "status": ("TEXT", True),
    "delivered_at": ("VARCHAR(27)", False),
    "confirmed_at": ("VARCHAR(27)", False),
    "closed_at": ("VARCHAR(27)", False),
}
TOMBSTONE_COLUMNS = {
    "id": ("VARCHAR(36)", True),
    "deletion_request_id": ("VARCHAR(36)", False),
    "child_id": ("VARCHAR(36)", True),
    "range_start": ("VARCHAR(27)", False),
    "range_end": ("VARCHAR(27)", True),
    "end_local_date": ("VARCHAR(10)", True),
    "end_day_cleared_at": ("VARCHAR(27)", False),
    "created_at": ("VARCHAR(27)", True),
}
JOURNAL_COLUMNS = {"id": ("INTEGER", True), "applied_seq": ("INTEGER", True)}

CREATED = T0 + dt.timedelta(days=2)
LATER = (CREATED + dt.timedelta(minutes=5)).strftime(ISO)


# ----------------------------------------------------------------------------- fixtures
@pytest.fixture
def at_0008(at_0007: Path, cipher: FieldCipher) -> Path:
    """The 0007 database of the 0008 tests, upgraded, with a ``COMMAND_ISSUED`` record."""
    migrate(at_0007, "0008")
    parent_id, device_id = a_parent_and_device(at_0007)
    with connect(at_0007) as db:
        append_record(
            db,
            cipher,
            parent_id,
            "COMMAND_ISSUED",
            "DEVICE",
            target_id=device_id,
            new_value={"command_id": str(uuid.uuid4()), "type": "LOCK"},
        )
    return at_0007


@pytest.fixture
def at_0009(at_0008: Path) -> Path:
    migrate(at_0008, "0009")
    return at_0008


# ----------------------------------------------------------------------------- helpers
def columns_of(path: Path, table: str) -> dict[str, tuple[str, bool]]:
    with connect(path) as db:
        return {
            row[1]: (row[2], bool(row[3])) for row in db.execute(f"PRAGMA table_info('{table}')")
        }


def foreign_keys(path: Path, table: str) -> set[tuple[str, str, str]]:
    with connect(path) as db:
        return {(r[3], r[2], r[6]) for r in db.execute(f"PRAGMA foreign_key_list('{table}')")}


def unique_keys(path: Path, table: str) -> list[list[str]]:
    keys = []
    with connect(path) as db:
        for _, name, unique, *_ in db.execute(f"PRAGMA index_list('{table}')"):
            if unique:
                keys.append([r[2] for r in db.execute(f"PRAGMA index_info('{name}')")])
    return keys


def indexes(path: Path, table: str) -> dict[str, str]:
    return {
        name: re.sub(r"\s+", " ", sql or "")
        for kind, name, sql in schema_objects(path, table)
        if kind == "index"
    }


def a_child(path: Path) -> tuple[str, str, str]:
    """A parent, a live child of that parent and one of its devices."""
    with connect(path) as db:
        parent_id, child_id, device_id = db.execute(
            "SELECT d.parent_id, d.child_id, d.id FROM devices d LIMIT 1"
        ).fetchone()
    return str(parent_id), str(child_id), str(device_id)


def insert(path: Path, table: str, row: dict[str, Any]) -> None:
    with connect(path) as db:
        names, marks = ", ".join(row), ", ".join("?" * len(row))
        db.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", tuple(row.values()))  # noqa: S608


def insert_request(path: Path, **overrides: Any) -> str:
    """A raw request row; an all-data ``ACTIVITY`` request in progress unless changed."""
    parent_id, child_id, _ = a_child(path)
    row: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "parent_id": parent_id,
        "child_id": child_id,
        "range_start": None,
        "range_end": None,
        "requested_by_user_id": parent_id,
        "idempotency_key": None,
        "request_hash": None,
        "scope": "ACTIVITY",
        "server_status": "IN_PROGRESS",
        "server_completed_at": None,
        "journal_seq": None,
        "created_at": CREATED.strftime(ISO),
    }
    row.update(overrides)
    insert(path, REQUESTS, row)
    return str(row["id"])


def insert_instruction(path: Path, request_id: str | None = None, **overrides: Any) -> str:
    _, _, device_id = a_child(path)
    row: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "deletion_request_id": request_id or insert_request(path),
        "device_id": device_id,
        "status": "PENDING",
        "delivered_at": None,
        "confirmed_at": None,
        "closed_at": None,
    }
    row.update(overrides)
    insert(path, INSTRUCTIONS, row)
    return str(row["id"])


def insert_tombstone(path: Path, request_id: str | None = None, **overrides: Any) -> str:
    _, child_id, _ = a_child(path)
    row: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "deletion_request_id": request_id,
        "child_id": child_id,
        "range_start": None,
        "range_end": CREATED.strftime(ISO),
        "end_local_date": CREATED.date().isoformat(),
        "end_day_cleared_at": None,
        "created_at": CREATED.strftime(ISO),
    }
    row.update(overrides)
    insert(path, TOMBSTONES, row)
    return str(row["id"])


def counts(path: Path) -> list[int]:
    with connect(path) as db:
        return [
            db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
            for table in PRIVACY_TABLES
        ]


def deletion_requested_record(path: Path, cipher: FieldCipher) -> None:
    parent_id, child_id, _ = a_child(path)
    with connect(path) as db:
        append_record(
            db,
            cipher,
            parent_id,
            "ACTIVITY_DELETION_REQUESTED",
            "CHILD",
            target_id=child_id,
            new_value={
                "deletion_request_id": str(uuid.uuid4()),
                "range_start": None,
                "range_end": None,
            },
        )


# ----------------------------------------------------------------------------- tables
@pytest.mark.red(story="US8", task="T147")
def test_the_upgrade_creates_the_privacy_tables_as_documented(at_0009: Path) -> None:
    assert revision(at_0009) == "0009"
    assert columns_of(at_0009, REQUESTS) == REQUEST_COLUMNS
    assert columns_of(at_0009, INSTRUCTIONS) == INSTRUCTION_COLUMNS
    assert columns_of(at_0009, TOMBSTONES) == TOMBSTONE_COLUMNS
    assert columns_of(at_0009, JOURNAL) == JOURNAL_COLUMNS

    # child_id has no foreign key: requests and tombstones outlive a purged child (FR-079a).
    assert foreign_keys(at_0009, REQUESTS) == {("requested_by_user_id", "users", "SET NULL")}
    assert foreign_keys(at_0009, INSTRUCTIONS) == {
        ("deletion_request_id", REQUESTS, "CASCADE"),
        ("device_id", "devices", "CASCADE"),
    }
    assert foreign_keys(at_0009, TOMBSTONES) == {("deletion_request_id", REQUESTS, "SET NULL")}

    assert ["parent_id", "idempotency_key"] in unique_keys(at_0009, REQUESTS)
    assert ["deletion_request_id", "device_id"] in unique_keys(at_0009, INSTRUCTIONS)
    assert ["deletion_request_id"] in unique_keys(at_0009, TOMBSTONES)

    requests = indexes(at_0009, REQUESTS)
    assert requests["ix_data_deletion_requests_parent_id_child_id_created_at"].endswith(
        "(parent_id, child_id, created_at)"
    )
    assert requests["ix_data_deletion_requests_in_progress"].endswith(
        "(created_at) WHERE server_status = 'IN_PROGRESS'"
    )
    assert indexes(at_0009, INSTRUCTIONS)[
        "ix_device_deletion_instructions_device_id_status"
    ].endswith("(device_id, status)")
    tombstones = indexes(at_0009, TOMBSTONES)
    assert tombstones["ix_deletion_tombstones_child_id_range_end"].endswith("(child_id, range_end)")
    assert tombstones["ix_deletion_tombstones_end_day_open"].endswith(
        "(end_local_date) WHERE end_day_cleared_at IS NULL"
    )
    with connect(at_0009) as db:
        assert db.execute(f"SELECT id, applied_seq FROM {JOURNAL}").fetchall() == [(1, 0)]  # noqa: S608
    assert counts(at_0009) == [0, 0, 0]


@pytest.mark.red(story="US8", task="T147")
def test_valid_rows_of_every_shape_are_accepted(at_0009: Path) -> None:
    ranged = insert_request(
        at_0009,
        range_start=(CREATED - dt.timedelta(days=3)).strftime(ISO),
        range_end=CREATED.strftime(ISO),
        idempotency_key=str(uuid.uuid4()),
        request_hash=b"\x01" * 32,
        journal_seq=1,
    )
    insert_request(at_0009, scope="CHILD")
    insert_request(at_0009, server_status="COMPLETED", server_completed_at=LATER)
    insert_tombstone(at_0009, ranged, end_day_cleared_at=LATER)
    for status, extra in (
        ("PENDING", {}),
        ("DELIVERED", {"delivered_at": LATER}),
        ("CONFIRMED", {"delivered_at": LATER, "confirmed_at": LATER, "closed_at": LATER}),
        ("UNCONFIRMABLE", {"closed_at": LATER}),
    ):
        insert_instruction(at_0009, status=status, **extra)


@pytest.mark.red(story="US8", task="T147")
@pytest.mark.parametrize(
    ("table", "overrides"),
    [
        (REQUESTS, {"scope": "ACCOUNT"}),
        (REQUESTS, {"server_status": "CANCELLED"}),
        (REQUESTS, {"scope": "CHILD", "range_end": LATER}),  # a CHILD request has no range
        (REQUESTS, {"scope": "CHILD", "range_start": CREATED.strftime(ISO)}),
        (REQUESTS, {"range_start": LATER, "range_end": CREATED.strftime(ISO)}),
        (REQUESTS, {"range_start": LATER, "range_end": LATER}),
        (REQUESTS, {"server_status": "COMPLETED"}),  # without its time
        (REQUESTS, {"server_completed_at": LATER}),  # in progress with a completion time
        (INSTRUCTIONS, {"status": "DONE"}),
        (INSTRUCTIONS, {"status": "CONFIRMED", "closed_at": LATER}),  # without confirmed_at
        (INSTRUCTIONS, {"confirmed_at": LATER}),  # pending with confirmed_at
        (INSTRUCTIONS, {"status": "UNCONFIRMABLE"}),  # closed without closed_at
        (INSTRUCTIONS, {"status": "CONFIRMED", "confirmed_at": LATER}),  # without closed_at
        (INSTRUCTIONS, {"closed_at": LATER}),  # open with closed_at
    ],
)
def test_the_checks_refuse_what_the_model_forbids(
    at_0009: Path, table: str, overrides: dict[str, Any]
) -> None:
    write = insert_request if table == REQUESTS else insert_instruction
    with pytest.raises(sqlite3.IntegrityError):
        write(at_0009, **overrides)


@pytest.mark.red(story="US8", task="T147")
def test_there_is_exactly_one_journal_state_row(at_0009: Path) -> None:
    with connect(at_0009) as db, pytest.raises(sqlite3.IntegrityError):
        db.execute(f"INSERT INTO {JOURNAL} (id, applied_seq) VALUES (2, 0)")  # noqa: S608
    with connect(at_0009) as db, pytest.raises(sqlite3.IntegrityError):
        db.execute(f"INSERT INTO {JOURNAL} (id, applied_seq) VALUES (1, 0)")  # noqa: S608


@pytest.mark.red(story="US8", task="T147")
def test_deleting_a_request_cascades_to_instructions_and_frees_the_tombstone(
    at_0009: Path,
) -> None:
    request_id = insert_request(at_0009)
    insert_instruction(at_0009, request_id)
    tombstone_id = insert_tombstone(at_0009, request_id)
    with connect(at_0009) as db:
        db.execute(f"DELETE FROM {REQUESTS} WHERE id = ?", (request_id,))  # noqa: S608
        assert db.execute(f"SELECT count(*) FROM {INSTRUCTIONS}").fetchone()[0] == 0  # noqa: S608
        kept = db.execute(
            f"SELECT deletion_request_id FROM {TOMBSTONES} WHERE id = ?",  # noqa: S608
            (tombstone_id,),
        ).fetchone()
    assert tuple(kept) == (None,)  # the tombstone outlives its request (R-26)


# ----------------------------------------------------------------------------- household audit
@pytest.mark.red(story="US8", task="T147")
def test_the_rebuild_handles_foreign_keys_as_0008_and_leaves_a_clean_database(
    at_0008: Path,
) -> None:
    assert referencing_household(at_0008) == []
    migrate(at_0008, "0009")
    code = MIGRATION.read_text(encoding="utf-8").split('"""', 2)[2].lower()
    assert re.search(r"pragma\s+\w+\s*=", code) is None  # sets no PRAGMA
    assert "legacy_alter_table" not in code
    assert referencing_household(at_0008) == []
    clean_database(at_0008)
    downgrade(at_0008, "0008")
    clean_database(at_0008)


@pytest.mark.red(story="US8", task="T147")
def test_the_upgrade_keeps_every_household_row_chain_constraint_and_trigger(
    at_0008: Path, settings: Settings
) -> None:
    rows = household_values(at_0008)
    events = security_rows(at_0008)
    checks = check_names(at_0008, HOUSEHOLD)
    assert verify_all_chains(settings, at_0008) == [True, True]

    migrate(at_0008, "0009")

    assert household_values(at_0008) == rows  # every value of every row, in order
    assert security_rows(at_0008) == events
    assert check_names(at_0008, HOUSEHOLD) == checks
    assert verify_all_chains(settings, at_0008) == [True, True]
    assert triggers(at_0008, HOUSEHOLD) == {
        "household_audit_records_no_update",
        "household_audit_records_no_delete",
    }
    assert "ix_household_audit_records_parent_id_occurred_at" in indexes(at_0008, HOUSEHOLD)
    with connect(at_0008) as db, pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(f"UPDATE {HOUSEHOLD} SET new_value = NULL")  # noqa: S608
    with connect(at_0008) as db, pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(f"DELETE FROM {HOUSEHOLD}")  # noqa: S608


@pytest.mark.red(story="US8", task="T147")
def test_activity_deletion_requested_is_accepted_only_after_the_upgrade(
    at_0008: Path, cipher: FieldCipher, settings: Settings
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        deletion_requested_record(at_0008, cipher)
    migrate(at_0008, "0009")
    deletion_requested_record(at_0008, cipher)
    assert verify_all_chains(settings, at_0008) == [True, True]


@pytest.mark.red(story="US8", task="T147")
def test_the_policy_audit_table_is_untouched(at_0008: Path) -> None:
    before = (table_sql(at_0008, POLICY_AUDIT), schema_objects(at_0008, POLICY_AUDIT))
    with connect(at_0008) as db:
        rows = db.execute(f"SELECT * FROM {POLICY_AUDIT} ORDER BY rowid").fetchall()  # noqa: S608
    migrate(at_0008, "0009")
    assert (table_sql(at_0008, POLICY_AUDIT), schema_objects(at_0008, POLICY_AUDIT)) == before
    with connect(at_0008) as db:
        assert db.execute(f"SELECT * FROM {POLICY_AUDIT} ORDER BY rowid").fetchall() == rows  # noqa: S608


# ---------------------------------------------------------------- idempotence, downgrade
@pytest.mark.red(story="US8", task="T147")
def test_a_second_upgrade_is_a_no_op(at_0009: Path) -> None:
    with connect(at_0009) as db:
        before = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    migrate(at_0009, "0009")
    migrate(at_0009)
    with connect(at_0009) as db:
        after = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
        assert db.execute(f"SELECT id, applied_seq FROM {JOURNAL}").fetchall() == [(1, 0)]  # noqa: S608
    assert after == before


@pytest.mark.red(story="US8", task="T147")
def test_the_downgrade_restores_0008_with_every_row_and_chain(
    at_0008: Path, cipher: FieldCipher, settings: Settings
) -> None:
    sql_0008 = table_sql(at_0008, HOUSEHOLD)
    rows = household_values(at_0008)
    migrate(at_0008, "0009")

    downgrade(at_0008, "0008")

    assert revision(at_0008) == "0008"
    for table in (*PRIVACY_TABLES, JOURNAL):
        assert table_sql(at_0008, table) is None
    assert table_sql(at_0008, HOUSEHOLD) == sql_0008
    assert household_values(at_0008) == rows
    assert verify_all_chains(settings, at_0008) == [True, True]
    assert triggers(at_0008, HOUSEHOLD) == {
        "household_audit_records_no_update",
        "household_audit_records_no_delete",
    }
    with pytest.raises(sqlite3.IntegrityError):
        deletion_requested_record(at_0008, cipher)
    migrate(at_0008, "0009")
    assert counts(at_0008) == [0, 0, 0]


@pytest.mark.red(story="US8", task="T147")
@pytest.mark.parametrize("kind", ["request", "instruction", "tombstone", "audit"])
def test_the_downgrade_refuses_while_privacy_data_exists(
    at_0009: Path, cipher: FieldCipher, kind: str
) -> None:
    if kind == "request":
        insert_request(at_0009)
    elif kind == "instruction":
        insert_instruction(at_0009)
    elif kind == "tombstone":
        insert_tombstone(at_0009)
    else:
        deletion_requested_record(at_0009, cipher)
    rows = household_values(at_0009)
    before = counts(at_0009)
    with pytest.raises(Exception, match="0009"):
        downgrade(at_0009, "0008")
    assert revision(at_0009) == "0009"
    assert household_values(at_0009) == rows
    assert counts(at_0009) == before


@pytest.mark.red(story="US8", task="T147")
def test_the_migration_imports_only_the_column_types_from_the_application() -> None:
    tree = ast.parse(MIGRATION.read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert {name for name in imported if name.startswith("ogk")} == {"ogk.platform.db.types"}
