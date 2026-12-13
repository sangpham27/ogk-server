"""Migration ``0007_activity_events`` (tasks T352, T146; data-model.md §3.6; research R-58).

On throwaway databases only:

- from 0006 the upgrade creates ``activity_events`` and ``event_sync_records`` with exactly the
  columns, CHECKs, foreign keys, keys and indexes of data-model.md §3.6, and nothing else: no
  ``event_id``, address or clear-text subject on the event;
- the CHECKs refuse a non-zero duration for a type other than ``app_stop``, a subject pair with
  one side NULL, an unknown type and an unknown sync outcome;
- the PK makes ``(device_id, event_id)`` unique, per device;
- a second upgrade is a no-op; the downgrade to 0006 drops both tables and upgrading works again;
- like the earlier revisions, the migration imports nothing from ``ogk`` but the column types.
"""

from __future__ import annotations

import ast
import contextlib
import sqlite3
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests._support.db import downgrade, migrate

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-048", "FR-052", "FR-055", "FR-112")]

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "migrations" / "versions" / "0007_activity_events.py"

EVENT_COLUMNS = {
    "id": ("INTEGER", True),
    "ts": ("VARCHAR(27)", True),
    "device_id": ("VARCHAR(36)", True),
    "child_id": ("VARCHAR(36)", True),
    "type": ("TEXT", True),
    "subject_enc": ("BLOB", False),
    "subject_index": ("BLOB", False),  # length enforced by a CHECK
    "duration_sec": ("INTEGER", True),
    "policy_id": ("VARCHAR(36)", True),
}
SYNC_COLUMNS = {
    "device_id": ("VARCHAR(36)", True),
    "event_id": ("VARCHAR(36)", True),
    "outcome": ("TEXT", True),
    "event_ts": ("VARCHAR(27)", True),
    "activity_event_id": ("INTEGER", False),
    "received_at": ("VARCHAR(27)", True),
}


@contextlib.contextmanager
def database(path: Path) -> Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as connection:
        yield connection


@pytest.fixture
def at_0006(tmp_path: Path) -> Path:
    path = tmp_path / "throwaway.sqlite3"
    migrate(path, "0006")
    return path


def tables(db: sqlite3.Connection) -> set[str]:
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def columns(db: sqlite3.Connection, table: str) -> dict[str, tuple[str, bool]]:
    return {r[1]: (r[2], bool(r[3])) for r in db.execute(f"PRAGMA table_info('{table}')")}


def indexes(db: sqlite3.Connection, table: str) -> dict[str, list[str]]:
    names = [r[1] for r in db.execute(f"PRAGMA index_list('{table}')") if r[3] == "c"]
    return {n: [c[2] for c in db.execute(f"PRAGMA index_info('{n}')")] for n in names}


def fks(db: sqlite3.Connection, table: str) -> set[tuple[str, str, str]]:
    return {(r[3], r[2], r[6]) for r in db.execute(f"PRAGMA foreign_key_list('{table}')")}


def ddl(db: sqlite3.Connection, table: str) -> str:
    row = db.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()
    return str(row[0])


def test_the_upgrade_creates_exactly_the_documented_tables(at_0006: Path) -> None:
    migrate(at_0006, "0007")
    with database(at_0006) as db:
        assert {"activity_events", "event_sync_records"} <= tables(db)
        assert columns(db, "activity_events") == EVENT_COLUMNS
        assert columns(db, "event_sync_records") == SYNC_COLUMNS
        assert indexes(db, "activity_events") == {
            "ix_activity_events_child_id_ts": ["child_id", "ts"],
            "ix_activity_events_device_id_ts": ["device_id", "ts"],
            "ix_activity_events_report": [
                "child_id",
                "type",
                "ts",
                "subject_index",
                "duration_sec",
            ],
            "ix_activity_events_ts": ["ts"],
        }
        assert indexes(db, "event_sync_records") == {"ix_event_sync_records_event_ts": ["event_ts"]}
        assert fks(db, "activity_events") == {
            ("device_id", "devices", "CASCADE"),
            ("child_id", "children", "CASCADE"),
            ("policy_id", "policies", "CASCADE"),
        }
        assert fks(db, "event_sync_records") == {
            ("device_id", "devices", "CASCADE"),
            ("activity_event_id", "activity_events", "SET NULL"),
        }
        assert "PRIMARY KEY (device_id, event_id)" in ddl(db, "event_sync_records")
        for name in (
            "ck_activity_events_type",
            "ck_activity_events_duration_sec",
            "ck_activity_events_duration_only_app_stop",
            "ck_activity_events_subject_pair",
            "ck_activity_events_subject_index_length",
        ):
            assert name in ddl(db, "activity_events")
        assert "ck_event_sync_records_outcome" in ddl(db, "event_sync_records")


def _seed() -> tuple[str, str, str]:
    """Ids for a device, child and policy. The CHECK test runs with foreign keys off, so it needs
    no parent rows; the foreign keys themselves are checked by the schema test."""
    return str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())


def _event(db: sqlite3.Connection, seeded: tuple[str, str, str], **values: object) -> None:
    device, child, policy = seeded
    row: dict[str, object] = {
        "ts": "2026-12-12T09:00:00.000000Z",
        "device_id": device,
        "child_id": child,
        "type": "app_start",
        "subject_enc": b"\x01ciphertext",
        "subject_index": b"\x00" * 32,
        "duration_sec": 0,
        "policy_id": policy,
        **values,
    }
    names = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    db.execute(f"INSERT INTO activity_events ({names}) VALUES ({marks})", tuple(row.values()))  # noqa: S608


def test_the_checks_refuse_what_the_contract_forbids(at_0006: Path) -> None:
    migrate(at_0006, "0007")
    with database(at_0006) as db:
        seeded = _seed()
        _event(db, seeded)
        _event(db, seeded, type="app_stop", duration_sec=600)
        _event(db, seeded, type="unlock_request", subject_enc=None, subject_index=None)
        for bad in (
            {"type": "app_start", "duration_sec": 5},
            {"type": "keystroke"},
            {"duration_sec": 86401, "type": "app_stop"},
            {"subject_enc": None},
            {"subject_index": None},
            {"subject_index": b"\x00" * 31},
        ):
            with pytest.raises(sqlite3.IntegrityError):
                _event(db, seeded, **bad)

        device = seeded[0]
        event_id = str(uuid.uuid4())
        insert = (
            "INSERT INTO event_sync_records (device_id, event_id, outcome, event_ts, received_at)"
            " VALUES (?, ?, ?, '2026-12-12T09:00:00.000000Z', '2026-12-12T09:00:00.000000Z')"
        )
        db.execute(insert, (device, event_id, "ACCEPTED"))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(insert, (device, event_id, "DISCARDED"))  # unique per device
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(insert, (device, str(uuid.uuid4()), "REJECTED"))


def test_a_second_upgrade_is_a_no_op_and_the_downgrade_round_trips(at_0006: Path) -> None:
    migrate(at_0006, "0007")
    with database(at_0006) as db:
        before = db.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
        assert db.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0007"
    migrate(at_0006, "0007")
    with database(at_0006) as db:
        assert db.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall() == before
    downgrade(at_0006, "0006")
    with database(at_0006) as db:
        assert not {"activity_events", "event_sync_records"} & tables(db)
    migrate(at_0006)
    with database(at_0006) as db:
        assert {"activity_events", "event_sync_records"} <= tables(db)


def test_the_migration_imports_only_the_column_types_from_the_application() -> None:
    tree = ast.parse(MIGRATION.read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert {name for name in imported if name.startswith("ogk")} == {"ogk.platform.db.types"}
