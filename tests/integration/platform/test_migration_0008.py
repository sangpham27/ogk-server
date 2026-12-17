"""Migration ``0008_commands`` (tasks T370, T161; data-model.md §3.7; research R-69, R-75).

On throwaway databases only (the VPS never downgrades):

- from 0007 the upgrade creates ``remote_commands`` with exactly the columns, CHECKs, foreign
  keys, unique keys and indexes of data-model.md §3.7, and no ``child_request_id`` (User Story
  10 adds it);
- the CHECKs refuse a grant without 15 minutes, minutes on a lock, a failure code without
  ``FAILED`` (and the reverse), an ``EXPIRED`` row without ``closed_origin``, a terminal row
  without ``completed_at`` (and an open row with one), an expiry not after the creation, and
  unknown types, statuses, origins, failure codes and closing origins;
- ``household_audit_records`` is rebuilt so its action CHECK accepts ``COMMAND_ISSUED``: every
  row keeps every value and its order, each household's hash chain still verifies (the
  application's verifier, as ``ogk audit verify`` uses it), every constraint name is kept and
  both append-only triggers are re-created;
- ``policy_audit_records`` is untouched;
- a second upgrade is a no-op; the downgrade to 0007 drops ``remote_commands`` and restores the
  previous action CHECK with every row and chain intact, and refuses (changing nothing) while a
  ``COMMAND_ISSUED`` record exists, because deleting an audit record would break its chain;
- like the earlier revisions, the migration imports nothing from ``ogk`` but the column types.

The red run (before T161) failed on ``migrate(path, "0008")`` alone, so it never executed 0008.
"""

from __future__ import annotations

import ast
import datetime as dt
import re
import shutil
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest

from ogk.modules.audit.domain.records import HouseholdAuditRecord, to_json_text
from ogk.modules.audit.infrastructure.store import HOUSEHOLD_IP_AAD
from ogk.platform.config import Settings
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.value_objects import UtcInstant
from tests._support.db import downgrade, migrate
from tests.integration.platform.test_migration_0003 import (
    ISO,
    T0,
    add_household_chain,
    add_parent,
    add_security_events,
    connect,
    revision,
    schema_objects,
    security_rows,
    table_sql,
    verify_all_chains,
)
from tests.integration.platform.test_migration_0005 import add_child, add_device

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-057", "FR-121"),
]

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "migrations" / "versions" / "0008_commands.py"
HOUSEHOLD = "household_audit_records"
POLICY_AUDIT = "policy_audit_records"
COMMANDS = "remote_commands"

# data-model.md §3.7: column -> (declared type, NOT NULL).
COMMAND_COLUMNS = {
    "id": ("VARCHAR(36)", True),
    "parent_id": ("VARCHAR(36)", True),
    "device_id": ("VARCHAR(36)", True),
    "type": ("TEXT", True),
    "grant_minutes": ("INTEGER", False),
    "seq": ("INTEGER", True),
    "status": ("TEXT", True),
    "origin": ("TEXT", True),
    "issued_by_user_id": ("VARCHAR(36)", False),
    "idempotency_key": ("VARCHAR(36)", False),
    "request_hash": ("BLOB", False),
    "created_at": ("VARCHAR(27)", True),
    "expires_at": ("VARCHAR(27)", True),
    "delivered_at": ("VARCHAR(27)", False),
    "acknowledged_at": ("VARCHAR(27)", False),
    "completed_at": ("VARCHAR(27)", False),
    "failure_code": ("TEXT", False),
    "closed_origin": ("TEXT", False),
    "superseded_by_id": ("VARCHAR(36)", False),
}
OPEN = ("PENDING", "DELIVERED", "ACKNOWLEDGED")
EVERY_ACTION = (  # 0005's list, then the action 0008 adds
    ("PASSWORD_CHANGED", "PARENT_ACCOUNT"),
    ("PROFILE_UPDATED", "PARENT_ACCOUNT"),
    ("CHILD_CREATED", "CHILD"),
    ("CHILD_UPDATED", "CHILD"),
    ("CHILD_DELETED", "CHILD"),
    ("ENROLLMENT_CODE_ISSUED", "ENROLLMENT_CODE"),
    ("DEVICE_ENROLLED", "DEVICE"),
    ("DEVICE_RENAMED", "DEVICE"),
    ("DEVICE_REVOKED", "DEVICE"),
    ("DEVICE_REMOVED", "DEVICE"),
)
HOUSEHOLD_ALL_COLUMNS = (
    "id, parent_id, seq, action, target_type, target_id, actor_type, actor_user_id,"
    " actor_device_id, occurred_at, source_ip_enc, previous_value, new_value, prev_hash,"
    " record_hash, hash_version, origin, origin_run_at"
)


# ----------------------------------------------------------------------------- fixtures
@pytest.fixture
def cipher(settings: Settings) -> FieldCipher:
    return FieldCipher(settings.data_key_bytes(), settings.active_data_key_id)


def append_record(
    db: sqlite3.Connection,
    cipher: FieldCipher,
    parent_id: str,
    action: str,
    target_type: str,
    *,
    target_id: str | None = None,
    new_value: dict[str, Any] | None = None,
) -> None:
    """A version-3 parent entry chained to the household's last record, hashed and encrypted
    as the application's recorder writes it."""
    seq, prev = db.execute(
        f"SELECT seq, record_hash FROM {HOUSEHOLD} WHERE parent_id = ?"  # noqa: S608
        " ORDER BY seq DESC LIMIT 1",
        (parent_id,),
    ).fetchone()
    record = HouseholdAuditRecord(
        id=uuid.uuid4(),
        parent_id=uuid.UUID(parent_id),
        seq=seq + 1,
        action=action,
        target_type=target_type,
        target_id=uuid.UUID(target_id) if target_id else uuid.uuid4(),
        actor_type="PARENT",
        actor_user_id=uuid.UUID(parent_id),
        actor_device_id=None,
        occurred_at=UtcInstant(T0 + dt.timedelta(hours=1, minutes=seq)),
        source_ip=f"203.0.113.{seq % 250 + 1}",
        previous_value=None,
        new_value=to_json_text(new_value or {"n": seq}),
        prev_hash=prev,
        hash_version=3,
    )
    db.execute(
        f"INSERT INTO {HOUSEHOLD} ({HOUSEHOLD_ALL_COLUMNS})"  # noqa: S608 - fixed names
        " VALUES (?, ?, ?, ?, ?, ?, 'PARENT', ?, NULL, ?, ?, NULL, ?, ?, ?, 3, NULL, NULL)",
        (
            str(record.id),
            parent_id,
            record.seq,
            action,
            target_type,
            str(record.target_id),
            parent_id,
            record.occurred_at.value.strftime(ISO),
            cipher.encrypt(record.source_ip or "", aad=HOUSEHOLD_IP_AAD),
            record.new_value,
            record.prev_hash,
            record.computed_hash(),
        ),
    )


@pytest.fixture
def at_0007(tmp_path: Path, cipher: FieldCipher, settings: Settings) -> Path:
    """A 0007 database at the application's path: two households whose chains hold US1
    (version-1) records and then a version-3 record of every action, security events, live and
    deleted children and a device each."""
    original = tmp_path / "original" / "ogk.sqlite3"
    original.parent.mkdir()
    migrate(original, "0002")
    parents = []
    with connect(original) as db:
        for count in (3, 2):
            parent_id = uuid.uuid4()
            parents.append(str(parent_id))
            add_parent(db, parent_id)
            add_household_chain(db, cipher, parent_id, count)
            add_security_events(db, cipher, parent_id)
    migrate(original, "0004")
    with connect(original) as db:
        for parent_id in parents:
            child = add_child(db, uuid.UUID(parent_id))
            add_device(db, uuid.UUID(parent_id), child)
            add_child(db, uuid.UUID(parent_id), deleted=True)
    migrate(original, "0007")
    with connect(original) as db:
        for parent_id in parents:
            for action, target_type in EVERY_ACTION:
                append_record(db, cipher, parent_id, action, target_type)
    settings.database_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(original, settings.database_file)
    return settings.database_file


@pytest.fixture
def at_0008(at_0007: Path) -> Path:
    migrate(at_0007, "0008")
    return at_0007


# ----------------------------------------------------------------------------- helpers
def household_values(path: Path) -> list[tuple[Any, ...]]:
    with connect(path) as db:
        return db.execute(
            f"SELECT {HOUSEHOLD_ALL_COLUMNS} FROM {HOUSEHOLD} ORDER BY rowid"  # noqa: S608
        ).fetchall()


def check_names(path: Path, table: str) -> set[str]:
    return set(re.findall(r"CONSTRAINT (\w+) CHECK", table_sql(path, table) or ""))


def triggers(path: Path, table: str) -> set[str]:
    return {name for kind, name, _ in schema_objects(path, table) if kind == "trigger"}


def a_parent_and_device(path: Path) -> tuple[str, str]:
    with connect(path) as db:
        parent_id, device_id = db.execute("SELECT parent_id, id FROM devices LIMIT 1").fetchone()
    return str(parent_id), str(device_id)


def insert_command(path: Path, **overrides: Any) -> None:
    """A raw command row; a valid PENDING LOCK unless ``overrides`` change it."""
    parent_id, device_id = a_parent_and_device(path)
    created = T0 + dt.timedelta(days=1)
    row: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "parent_id": parent_id,
        "device_id": device_id,
        "type": "LOCK",
        "grant_minutes": None,
        "seq": None,
        "status": "PENDING",
        "origin": "PARENT",
        "issued_by_user_id": parent_id,
        "idempotency_key": None,
        "request_hash": None,
        "created_at": created.strftime(ISO),
        "expires_at": (created + dt.timedelta(minutes=10)).strftime(ISO),
        "delivered_at": None,
        "acknowledged_at": None,
        "completed_at": None,
        "failure_code": None,
        "closed_origin": None,
        "superseded_by_id": None,
    }
    row.update(overrides)
    with connect(path) as db:
        if row["seq"] is None:
            query = f"SELECT coalesce(max(seq), 0) + 1 FROM {COMMANDS} WHERE device_id = ?"  # noqa: S608
            row["seq"] = db.execute(query, (row["device_id"],)).fetchone()[0]
        names, marks = ", ".join(row), ", ".join("?" * len(row))
        db.execute(f"INSERT INTO {COMMANDS} ({names}) VALUES ({marks})", tuple(row.values()))  # noqa: S608


def command_issued_record(path: Path, cipher: FieldCipher) -> None:
    parent_id, device_id = a_parent_and_device(path)
    with connect(path) as db:
        append_record(
            db,
            cipher,
            parent_id,
            "COMMAND_ISSUED",
            "DEVICE",
            target_id=device_id,
            new_value={"command_id": str(uuid.uuid4()), "type": "LOCK"},
        )


# ----------------------------------------------------------------------------- remote_commands
def test_the_upgrade_creates_remote_commands_as_documented(at_0008: Path) -> None:
    assert revision(at_0008) == "0008"
    with connect(at_0008) as db:
        columns = {
            row[1]: (row[2], bool(row[3])) for row in db.execute(f"PRAGMA table_info('{COMMANDS}')")
        }
        fks = {(r[3], r[2], r[6]) for r in db.execute(f"PRAGMA foreign_key_list('{COMMANDS}')")}
        uniques = []
        for _, name, unique, *_ in db.execute(f"PRAGMA index_list('{COMMANDS}')"):
            if unique:
                uniques.append([r[2] for r in db.execute(f"PRAGMA index_info('{name}')")])
    assert columns == COMMAND_COLUMNS  # no child_request_id: User Story 10 adds it
    assert fks == {
        ("device_id", "devices", "CASCADE"),
        ("issued_by_user_id", "users", "SET NULL"),
        ("superseded_by_id", "remote_commands", "SET NULL"),
    }
    assert ["device_id", "seq"] in uniques
    assert ["issued_by_user_id", "idempotency_key"] in uniques
    indexes = {
        name: sql for kind, name, sql in schema_objects(at_0008, COMMANDS) if kind == "index"
    }
    open_predicate = "status IN ('PENDING', 'DELIVERED', 'ACKNOWLEDGED')"
    assert re.sub(r"\s+", " ", indexes["ix_remote_commands_open"]).endswith(
        f"(device_id, seq) WHERE {open_predicate}"
    )
    assert re.sub(r"\s+", " ", indexes["ix_remote_commands_open_expiry"]).endswith(
        f"(expires_at) WHERE {open_predicate}"
    )
    assert "ix_remote_commands_completed_at" in indexes
    assert "ix_remote_commands_device_id_created_at" in indexes


def test_valid_rows_of_every_shape_are_accepted(at_0008: Path) -> None:
    done = (T0 + dt.timedelta(days=1, minutes=5)).strftime(ISO)
    insert_command(at_0008)
    insert_command(at_0008, type="GRANT_EXTRA_TIME", grant_minutes=15)
    insert_command(at_0008, status="EXECUTED", completed_at=done)
    insert_command(at_0008, status="FAILED", completed_at=done, failure_code="SUPERSEDED_ON_DEVICE")
    insert_command(at_0008, status="EXPIRED", completed_at=done, closed_origin="DEVICE_REVOKED")
    insert_command(at_0008, status="SUPERSEDED", completed_at=done, closed_origin="SUPERSEDED")
    insert_command(at_0008, type="GRANT_EXTRA_TIME", grant_minutes=15, origin="CHILD_REQUEST")


DONE = (T0 + dt.timedelta(days=1, minutes=5)).strftime(ISO)


@pytest.mark.parametrize(
    "overrides",
    [
        {"type": "GRANT_15_MIN"},
        {"type": "GRANT_EXTRA_TIME"},  # no minutes
        {"type": "GRANT_EXTRA_TIME", "grant_minutes": 30},
        {"grant_minutes": 15},  # minutes on a lock
        {"status": "CANCELLED", "completed_at": DONE},
        {"origin": "ADMIN"},
        {"failure_code": "ENFORCEMENT_ERROR"},  # a code without FAILED
        {"status": "FAILED", "completed_at": DONE},  # FAILED without a code
        {"status": "FAILED", "completed_at": DONE, "failure_code": "AGENT_SAID_SO"},
        {"status": "EXPIRED", "completed_at": DONE},  # without closed_origin
        {"status": "EXPIRED", "completed_at": DONE, "closed_origin": "SUPERSEDED"},
        {"status": "SUPERSEDED", "completed_at": DONE, "closed_origin": "EXPIRY"},
        {"status": "EXPIRED", "completed_at": DONE, "closed_origin": "ADMIN"},
        {"closed_origin": "EXPIRY"},  # on an open command
        {"status": "EXECUTED"},  # terminal without completed_at
        {"completed_at": DONE},  # open with completed_at
        {"expires_at": (T0 + dt.timedelta(days=1)).strftime(ISO)},  # not after created_at
    ],
)
def test_the_checks_refuse_what_the_contract_forbids(
    at_0008: Path, overrides: dict[str, Any]
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        insert_command(at_0008, **overrides)


def test_seq_is_unique_per_device_and_a_device_delete_cascades(at_0008: Path) -> None:
    insert_command(at_0008, seq=1)
    with pytest.raises(sqlite3.IntegrityError):
        insert_command(at_0008, seq=1)
    _, device_id = a_parent_and_device(at_0008)
    with connect(at_0008) as db:
        db.execute("DELETE FROM devices WHERE id = ?", (device_id,))
        count = f"SELECT count(*) FROM {COMMANDS} WHERE device_id = ?"  # noqa: S608
        assert db.execute(count, (device_id,)).fetchone()[0] == 0


# ----------------------------------------------------------------------------- household audit
def referencing_household(path: Path) -> list[str]:
    """Tables with a foreign key that references ``household_audit_records``."""
    with connect(path) as db:
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return [
            name
            for name in names
            for fk in db.execute(f"PRAGMA foreign_key_list('{name}')")
            if fk[2] == HOUSEHOLD
        ]


def clean_database(path: Path) -> None:
    with connect(path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def test_the_rebuild_handles_foreign_keys_as_0005_and_leaves_a_clean_database(
    at_0007: Path,
) -> None:
    # No table references the audit table, so renaming it during the rebuild rewrites nothing.
    assert referencing_household(at_0007) == []
    # Same handling as 0005: no PRAGMA of its own (the engine keeps foreign_keys=ON and
    # legacy_alter_table stays at its default, off).
    for name in ("0005_policies.py", "0008_commands.py"):
        code = (MIGRATION.parent / name).read_text(encoding="utf-8").split('"""', 2)[2].lower()
        assert re.search(r"pragma\s+\w+\s*=", code) is None  # sets no PRAGMA
        assert "legacy_alter_table" not in code
    migrate(at_0007, "0008")
    assert referencing_household(at_0007) == []
    clean_database(at_0007)
    downgrade(at_0007, "0007")
    clean_database(at_0007)


def test_the_upgrade_keeps_every_household_row_chain_constraint_and_trigger(
    at_0007: Path, settings: Settings
) -> None:
    rows = household_values(at_0007)
    actions = {row[3] for row in rows}
    assert {action for action, _ in EVERY_ACTION} <= actions
    events = security_rows(at_0007)
    checks = check_names(at_0007, HOUSEHOLD)
    assert verify_all_chains(settings, at_0007) == [True, True]

    migrate(at_0007, "0008")

    assert household_values(at_0007) == rows  # every value of every row, in order
    assert security_rows(at_0007) == events
    assert check_names(at_0007, HOUSEHOLD) == checks
    assert verify_all_chains(settings, at_0007) == [True, True]
    assert triggers(at_0007, HOUSEHOLD) == {
        "household_audit_records_no_update",
        "household_audit_records_no_delete",
    }
    assert "ix_household_audit_records_parent_id_occurred_at" in {
        name for kind, name, _ in schema_objects(at_0007, HOUSEHOLD) if kind == "index"
    }
    with connect(at_0007) as db, pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(f"UPDATE {HOUSEHOLD} SET new_value = NULL")  # noqa: S608
    with connect(at_0007) as db, pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(f"DELETE FROM {HOUSEHOLD}")  # noqa: S608


def test_command_issued_is_accepted_only_after_the_upgrade(
    at_0007: Path, cipher: FieldCipher, settings: Settings
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        command_issued_record(at_0007, cipher)
    migrate(at_0007, "0008")
    command_issued_record(at_0007, cipher)
    assert verify_all_chains(settings, at_0007) == [True, True]


def test_the_policy_audit_table_is_untouched(at_0007: Path) -> None:
    before = (table_sql(at_0007, POLICY_AUDIT), schema_objects(at_0007, POLICY_AUDIT))
    with connect(at_0007) as db:
        rows = db.execute(f"SELECT * FROM {POLICY_AUDIT} ORDER BY rowid").fetchall()  # noqa: S608
    migrate(at_0007, "0008")
    assert (table_sql(at_0007, POLICY_AUDIT), schema_objects(at_0007, POLICY_AUDIT)) == before
    with connect(at_0007) as db:
        assert db.execute(f"SELECT * FROM {POLICY_AUDIT} ORDER BY rowid").fetchall() == rows  # noqa: S608


# ---------------------------------------------------------------- idempotence, downgrade
def test_a_second_upgrade_is_a_no_op(at_0008: Path) -> None:
    with connect(at_0008) as db:
        before = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    migrate(at_0008, "0008")
    migrate(at_0008, "0008")
    with connect(at_0008) as db:
        after = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    assert after == before


def test_the_downgrade_restores_0007_with_every_row_and_chain(
    at_0007: Path, cipher: FieldCipher, settings: Settings
) -> None:
    sql_0007 = table_sql(at_0007, HOUSEHOLD)
    rows = household_values(at_0007)
    migrate(at_0007, "0008")
    insert_command(at_0007)

    downgrade(at_0007, "0007")

    assert revision(at_0007) == "0007"
    assert table_sql(at_0007, COMMANDS) is None
    assert table_sql(at_0007, HOUSEHOLD) == sql_0007
    assert household_values(at_0007) == rows
    assert verify_all_chains(settings, at_0007) == [True, True]
    assert triggers(at_0007, HOUSEHOLD) == {
        "household_audit_records_no_update",
        "household_audit_records_no_delete",
    }
    with pytest.raises(sqlite3.IntegrityError):
        command_issued_record(at_0007, cipher)
    migrate(at_0007, "0008")
    assert table_sql(at_0007, COMMANDS) is not None


def test_the_downgrade_refuses_while_a_command_issued_record_exists(
    at_0008: Path, cipher: FieldCipher
) -> None:
    command_issued_record(at_0008, cipher)
    rows = household_values(at_0008)
    with pytest.raises(Exception, match="COMMAND_ISSUED"):
        downgrade(at_0008, "0007")
    assert revision(at_0008) == "0008"
    assert household_values(at_0008) == rows
    assert table_sql(at_0008, COMMANDS) is not None


def test_the_migration_imports_only_the_column_types_from_the_application() -> None:
    tree = ast.parse(MIGRATION.read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert {name for name in imported if name.startswith("ogk")} == {"ogk.platform.db.types"}
