"""Migration 0005: the policies schema and the audit-table rebuilds (T303, T107; R-39 - R-41).

0005 adds the policy, classification, exemption and device-policy tables, seeds the six
categories and the exemption baseline, and rebuilds both audit tables (constitution 1.1.0):

- ``policy_audit_records`` (no writer before User Story 3; the upgrade aborts if it holds any row)
  gains ``origin``, ``origin_run_at`` and ``hash_version`` with the actor, address and origin
  CHECKs of data-model.md §3.9;
- ``household_audit_records`` gains ``origin`` and ``origin_run_at`` and hash version 3, whose
  CHECKs apply to version-3 rows only, so legacy rows (versions 1 and 2) stay valid.

The default-policy backfill, the last step of 0005 (T311), has its own tests in
test_migration_0005_backfill.py. Here it means each live child of the fixture already holds a
child policy after the upgrade, so tests that write policy rows of their own use a child (and a
device) added after the upgrade. Downgrades run on throwaway databases only (the VPS never
downgrades).
"""

from __future__ import annotations

import json
import shutil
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
    add_household_chain,
    add_parent,
    add_security_events,
    add_system_entry,
    connect,
    revision,
    schema_objects,
    security_rows,
    table_sql,
    verify_all_chains,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-100", "FR-090", "FR-038", "FR-074", "NFR-010"),
]

ROOT = Path(__file__).resolve().parents[3]
BASELINE = ROOT / "docs/contract-pack/v1/exemption-baseline.json"
HOUSEHOLD = "household_audit_records"
POLICY_AUDIT = "policy_audit_records"
NEW_TABLES = (
    "domain_categories",
    "domain_classifications",
    "exempted_resources",
    "system_revisions",
    "policies",
    "policy_versions",
    "policy_app_rules",
    "policy_domain_rules",
    "policy_category_settings",
    "device_policy_state",
)
CATEGORIES = {
    "EDUCATION",
    "ENTERTAINMENT",
    "SOCIAL_NETWORKING",
    "GAMING",
    "AGE_INAPPROPRIATE",
    "UNCLASSIFIED",
}
DEFAULT_DAY = "0" * 12 + "1" * 32 + "0" * 4
RUN_AT = T0.strftime(ISO)


# ----------------------------------------------------------------------------- fixtures
@pytest.fixture
def cipher(settings: Settings) -> FieldCipher:
    return FieldCipher(settings.data_key_bytes(), settings.active_data_key_id)


def add_child(db: sqlite3.Connection, parent_id: uuid.UUID, *, deleted: bool = False) -> str:
    child_id, now = str(uuid.uuid4()), RUN_AT
    db.execute(
        "INSERT INTO children (id, parent_id, display_name_enc, age_band, time_zone, version,"
        " created_at, updated_at, deleted_at) VALUES (?, ?, x'00', 'AGE_6_11', 'Europe/Berlin',"
        " 1, ?, ?, ?)",
        (child_id, str(parent_id), now, now, now if deleted else None),
    )
    return child_id


def add_device(db: sqlite3.Connection, parent_id: uuid.UUID, child_id: str) -> str:
    device_id, now = str(uuid.uuid4()), RUN_AT
    db.execute(
        "INSERT INTO devices (id, parent_id, child_id, fingerprint_hmac, name, agent_version,"
        " os_version, status, consent_by_user_id, consent_at, consent_text_version, command_seq,"
        " enrolled_at, version) VALUES (?, ?, ?, ?, 'Study PC', '1.0.0', 'Windows 11', 'ACTIVE',"
        " ?, ?, 'v1', 0, ?, 1)",
        (device_id, str(parent_id), child_id, uuid.uuid4().bytes * 2, str(parent_id), now, now),
    )
    return device_id


@pytest.fixture
def at_0004(tmp_path: Path, cipher: FieldCipher, settings: Settings) -> Path:
    """A 0004 database at the application's path: two households with US1 audit chains,
    security events, live and deleted children, devices, and one legacy version-2 SYSTEM entry."""
    original = tmp_path / "original" / "ogk.sqlite3"
    original.parent.mkdir()
    migrate(original, "0002")
    parents = []
    with connect(original) as db:
        for count in (4, 2):
            parent_id = uuid.uuid4()
            parents.append(parent_id)
            add_parent(db, parent_id)
            add_household_chain(db, cipher, parent_id, count)
            add_security_events(db, cipher, parent_id)
    migrate(original, "0004")
    with connect(original) as db:
        for parent_id in parents:
            child = add_child(db, parent_id)
            add_device(db, parent_id, child)
            add_child(db, parent_id, deleted=True)
    add_system_entry(original)  # legacy: version 2, no origin, placeholder hash
    settings.database_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(original, settings.database_file)
    return settings.database_file


@pytest.fixture
def at_0005(at_0004: Path) -> Path:
    migrate(at_0004, "0005")
    return at_0004


# ----------------------------------------------------------------------------- helpers
def household_values(path: Path) -> list[tuple[Any, ...]]:
    """Every 0004 column of every household row, in chain order."""
    columns = (
        "id, parent_id, seq, action, target_type, target_id, actor_type, actor_user_id,"
        " actor_device_id, occurred_at, source_ip_enc, previous_value, new_value, prev_hash,"
        " record_hash, hash_version"
    )
    with connect(path) as db:
        return db.execute(
            f"SELECT {columns} FROM {HOUSEHOLD} ORDER BY parent_id, seq"  # noqa: S608
        ).fetchall()


def columns_of(path: Path, table: str) -> dict[str, tuple[Any, ...]]:
    with connect(path) as db:
        return {row[1]: row for row in db.execute(f"PRAGMA table_info('{table}')")}


def triggers_of(path: Path, table: str) -> set[str]:
    return {name for kind, name, _ in schema_objects(path, table) if kind == "trigger"}


def a_parent_and_child(path: Path) -> tuple[str, str]:
    with connect(path) as db:
        row = db.execute("SELECT parent_id, id FROM children WHERE deleted_at IS NULL").fetchone()
    return str(row[0]), str(row[1])


def a_device(path: Path) -> tuple[str, str, str]:
    with connect(path) as db:
        row = db.execute("SELECT parent_id, child_id, id FROM devices LIMIT 1").fetchone()
    return str(row[0]), str(row[1]), str(row[2])


def fresh_child_and_device(db: sqlite3.Connection, parent_id: str) -> tuple[str, str]:
    """A live child and its device added after the upgrade: no backfilled policy."""
    child_id = add_child(db, uuid.UUID(parent_id))
    return child_id, add_device(db, uuid.UUID(parent_id), child_id)


def next_seq(db: sqlite3.Connection, table: str, parent_id: str) -> int:
    sql = f"SELECT coalesce(max(seq), 0) + 1 FROM {table} WHERE parent_id = ?"  # noqa: S608
    return int(db.execute(sql, (parent_id,)).fetchone()[0])


def insert_household(path: Path, **overrides: Any) -> None:
    """A raw household entry (bypassing the application); a valid version-3 parent entry unless
    ``overrides`` change it. A value of ``...`` leaves the column out."""
    parent_id = overrides.pop("parent_id", None) or a_parent_and_child(path)[0]
    with connect(path) as db:
        row: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "parent_id": parent_id,
            "seq": next_seq(db, HOUSEHOLD, parent_id),
            "action": "CHILD_UPDATED",
            "target_type": "CHILD",
            "target_id": str(uuid.uuid4()),
            "actor_type": "PARENT",
            "actor_user_id": parent_id,
            "actor_device_id": None,
            "occurred_at": RUN_AT,
            "source_ip_enc": b"\x00",
            "previous_value": None,
            "new_value": None,
            "prev_hash": bytes(32),
            "record_hash": bytes(32),
            "hash_version": 3,
            "origin": None,
            "origin_run_at": None,
        }
        row.update(overrides)
        row = {k: v for k, v in row.items() if v is not ...}
        names = ", ".join(row)
        marks = ", ".join("?" * len(row))
        db.execute(f"INSERT INTO {HOUSEHOLD} ({names}) VALUES ({marks})", tuple(row.values()))  # noqa: S608


def insert_policy_audit(path: Path, **overrides: Any) -> None:
    """A raw policy audit entry; a valid parent entry unless ``overrides`` change it."""
    parent_id, child_id = a_parent_and_child(path)
    with connect(path) as db:
        row: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "parent_id": parent_id,
            "seq": next_seq(db, POLICY_AUDIT, parent_id),
            "child_id": child_id,
            "policy_id": str(uuid.uuid4()),
            "device_id": None,
            "action": "POLICY_PUBLISHED",
            "policy_version": 2,
            "actor_user_id": parent_id,
            "actor_role": "PARENT",
            "occurred_at": RUN_AT,
            "source_ip_enc": b"\x00",
            "origin": None,
            "origin_run_at": None,
            "previous_value": None,
            "new_value": "{}",
            "prev_hash": bytes(32),
            "record_hash": bytes(32),
            "hash_version": 1,
            "created_at": RUN_AT,
        }
        row.update(overrides)
        row = {k: v for k, v in row.items() if v is not ...}
        names = ", ".join(row)
        marks = ", ".join("?" * len(row))
        db.execute(f"INSERT INTO {POLICY_AUDIT} ({names}) VALUES ({marks})", tuple(row.values()))  # noqa: S608


def system_policy_entry() -> dict[str, Any]:
    return {
        "action": "POLICY_CREATED",
        "policy_version": 1,
        "actor_user_id": None,
        "actor_role": "SYSTEM",
        "source_ip_enc": None,
        "origin": "migration:0005_policies",
        "origin_run_at": RUN_AT,
    }


def add_policy(db: sqlite3.Connection, parent_id: str, child_id: str, **extra: Any) -> str:
    row: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "parent_id": parent_id,
        "child_id": child_id,
        "scope": "CHILD",
        "device_id": None,
        "current_version": 1,
        "retired_at": None,
        "updated_at": RUN_AT,
    }
    row.update(extra)
    names, marks = ", ".join(row), ", ".join("?" * len(row))
    db.execute(f"INSERT INTO policies ({names}) VALUES ({marks})", tuple(row.values()))  # noqa: S608
    return str(row["id"])


def add_version(db: sqlite3.Connection, policy_id: str, **extra: Any) -> str:
    row: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "policy_id": policy_id,
        "version": 1,
        "weekday_quota_min": 120,
        "weekend_quota_min": 180,
        "schedule_slots": DEFAULT_DAY * 7,
        "safesearch_enabled": 1,
        "content_hash": bytes(32),
        "created_by_user_id": None,
        "created_at": RUN_AT,
    }
    row.update(extra)
    names, marks = ", ".join(row), ", ".join("?" * len(row))
    db.execute(f"INSERT INTO policy_versions ({names}) VALUES ({marks})", tuple(row.values()))  # noqa: S608
    return str(row["id"])


# ----------------------------------------------------------------------------- upgrade
def test_the_fixture_is_a_real_0004_database(at_0004: Path) -> None:
    assert revision(at_0004) == "0004"
    assert table_sql(at_0004, "policies") is None
    assert "origin" not in columns_of(at_0004, HOUSEHOLD)


def test_upgrading_creates_every_policy_table(at_0005: Path) -> None:
    assert revision(at_0005) == "0005"
    for table in NEW_TABLES:
        assert table_sql(at_0005, table) is not None, table


def test_upgrading_seeds_the_six_categories_and_the_exemption_baseline(at_0005: Path) -> None:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    expected = {
        (r["kind"], r["value"], int(r["include_subdomains"]), r["purpose"], r["label"])
        for r in baseline["resources"]
    }
    with connect(at_0005) as db:
        categories = {code for (code,) in db.execute("SELECT code FROM domain_categories")}
        exemptions = set(
            db.execute(
                "SELECT kind, value, include_subdomains, purpose, label FROM exempted_resources"
            ).fetchall()
        )
        revisions = dict(db.execute("SELECT name, revision FROM system_revisions").fetchall())
        classified = db.execute("SELECT count(*) FROM domain_classifications").fetchone()[0]
    assert categories == CATEGORIES
    assert exemptions == expected
    assert revisions == {"classification": 0, "exemptions": baseline["revision"]}
    assert classified == 0  # the dataset is seeded by User Story 4


def test_upgrading_keeps_every_household_row_chain_and_trigger(
    at_0004: Path, settings: Settings
) -> None:
    rows = household_values(at_0004)
    events = security_rows(at_0004)
    chains = verify_all_chains(settings, at_0004)
    assert chains.count(True) == 1  # the household with the placeholder SYSTEM entry breaks

    migrate(at_0004, "0005")

    assert household_values(at_0004) == rows  # every value of every row, in order
    assert security_rows(at_0004) == events
    assert verify_all_chains(settings, at_0004) == chains
    columns = columns_of(at_0004, HOUSEHOLD)
    assert {"origin", "origin_run_at", "hash_version"} <= set(columns)
    assert columns["hash_version"][3] == 1  # NOT NULL, no default
    assert columns["hash_version"][4] is None
    sql = f"SELECT count(*) FROM {HOUSEHOLD} WHERE origin IS NOT NULL"  # noqa: S608
    with connect(at_0004) as db:
        assert db.execute(sql).fetchone()[0] == 0
    assert triggers_of(at_0004, HOUSEHOLD) == {
        "household_audit_records_no_update",
        "household_audit_records_no_delete",
    }
    with connect(at_0004) as db, pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(f"UPDATE {HOUSEHOLD} SET new_value = NULL")  # noqa: S608


def test_the_policy_audit_table_is_rebuilt_with_origin_and_hash_version(at_0005: Path) -> None:
    columns = columns_of(at_0005, POLICY_AUDIT)
    assert {"origin", "origin_run_at", "hash_version"} <= set(columns)
    assert columns["hash_version"][3] == 1
    assert columns["hash_version"][4] is None
    assert triggers_of(at_0005, POLICY_AUDIT) == {
        "policy_audit_records_no_update",
        "policy_audit_records_no_delete",
    }
    insert_policy_audit(at_0005)
    with connect(at_0005) as db:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute(f"UPDATE {POLICY_AUDIT} SET new_value = NULL")  # noqa: S608
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute(f"DELETE FROM {POLICY_AUDIT}")  # noqa: S608


def test_the_upgrade_aborts_while_the_policy_audit_table_holds_a_row(at_0004: Path) -> None:
    """No writer existed before User Story 3; a row means something unexpected wrote one."""
    parent_id, child_id = a_parent_and_child(at_0004)
    with connect(at_0004) as db:
        db.execute(
            f"INSERT INTO {POLICY_AUDIT} (id, parent_id, seq, child_id, policy_id, action,"  # noqa: S608
            " actor_user_id, actor_role, occurred_at, source_ip_enc, prev_hash, record_hash,"
            " created_at) VALUES (?, ?, 1, ?, ?, 'POLICY_CREATED', ?, 'PARENT', ?, x'00', ?, ?, ?)",
            (
                str(uuid.uuid4()),
                parent_id,
                child_id,
                str(uuid.uuid4()),
                parent_id,
                RUN_AT,
                bytes(32),
                bytes(32),
                RUN_AT,
            ),
        )
    sql = table_sql(at_0004, POLICY_AUDIT)

    with pytest.raises(Exception, match=POLICY_AUDIT):
        migrate(at_0004, "0005")

    assert revision(at_0004) == "0004"
    assert table_sql(at_0004, POLICY_AUDIT) == sql
    assert table_sql(at_0004, "policies") is None


# ----------------------------------------------------------------------------- policy audit CHECKs
def test_valid_parent_and_system_policy_entries_are_accepted(at_0005: Path) -> None:
    insert_policy_audit(at_0005)
    insert_policy_audit(at_0005, **system_policy_entry())


@pytest.mark.parametrize(
    ("change", "check"),
    [
        ({"source_ip_enc": None}, "actor_has_source_ip"),  # a parent always has an address
        ({**system_policy_entry(), "source_ip_enc": b"\x00"}, "actor_has_source_ip"),
        ({**system_policy_entry(), "origin": None, "origin_run_at": None}, "origin"),
        ({"origin": "migration:0005_policies", "origin_run_at": RUN_AT}, "origin"),
        ({**system_policy_entry(), "origin_run_at": None}, "origin_run_at"),
        ({"hash_version": 2}, "hash_version"),
        ({"actor_role": "DEVICE"}, "actor_role"),
    ],
)
def test_the_policy_audit_checks_reject_bad_raw_entries(
    at_0005: Path, change: dict[str, Any], check: str
) -> None:
    with pytest.raises(sqlite3.IntegrityError, match=f"ck_{POLICY_AUDIT}_{check}"):
        insert_policy_audit(at_0005, **change)


def test_a_policy_entry_must_state_its_hash_version(at_0005: Path) -> None:
    with pytest.raises(sqlite3.IntegrityError, match=r"NOT NULL constraint failed: .*hash_version"):
        insert_policy_audit(at_0005, hash_version=...)


# ----------------------------------------------------------------------------- household CHECKs
def reuse_revocation(path: Path) -> dict[str, Any]:
    _, _, device_id = a_device(path)
    return {
        "action": "DEVICE_REVOKED",
        "target_type": "DEVICE",
        "target_id": device_id,
        "actor_type": "DEVICE",
        "actor_user_id": None,
        "actor_device_id": device_id,
        "source_ip_enc": None,
        "origin": "refresh-reuse",
        "origin_run_at": RUN_AT,
    }


def system_household_entry() -> dict[str, Any]:
    return {
        "actor_type": "SYSTEM",
        "actor_user_id": None,
        "source_ip_enc": None,
        "origin": "job:example",
        "origin_run_at": RUN_AT,
    }


def test_valid_version_3_household_entries_are_accepted(at_0005: Path) -> None:
    insert_household(at_0005)  # parent, with an address, no origin
    insert_household(at_0005, **reuse_revocation(at_0005))  # no address resolvable
    insert_household(at_0005, **{**reuse_revocation(at_0005), "source_ip_enc": b"\x00"})
    insert_household(at_0005, **system_household_entry())


def test_legacy_version_2_entries_stay_valid(at_0005: Path) -> None:
    """A version-2 SYSTEM entry without an origin is what the US2 application still writes until
    the refresh-reuse change (T308); version 2 keeps the 0004 rules."""
    insert_household(
        at_0005, actor_type="SYSTEM", actor_user_id=None, source_ip_enc=None, hash_version=2
    )


@pytest.mark.parametrize(
    ("change", "check"),
    [
        ({"source_ip_enc": None}, "actor_has_source_ip"),
        ("device-no-reuse", "actor_has_source_ip"),
        ({"actor_type": "SYSTEM", "actor_user_id": None, "source_ip_enc": None}, "origin"),
        ({**system_household_entry(), "origin": "refresh-reuse"}, "origin"),
        ({**system_household_entry(), "source_ip_enc": b"\x00"}, "origin"),
        ({"origin": "job:example", "origin_run_at": RUN_AT}, "origin"),
        ("reuse-renamed", "origin"),
        ({**system_household_entry(), "origin_run_at": None}, "origin_run_at"),
        ({"hash_version": 2, "origin": "job:example", "origin_run_at": RUN_AT}, "origin"),
        ({"hash_version": 4}, "hash_version"),
    ],
)
def test_the_household_checks_reject_bad_raw_entries(
    at_0005: Path, change: dict[str, Any] | str, check: str
) -> None:
    if change == "device-no-reuse":  # a device entry other than the reuse revocation
        change = {**reuse_revocation(at_0005), "origin": None, "origin_run_at": None}
    elif change == "reuse-renamed":  # the refresh-reuse origin on another action
        change = {**reuse_revocation(at_0005), "action": "DEVICE_RENAMED", "source_ip_enc": b"\x00"}
    assert isinstance(change, dict)
    with pytest.raises(sqlite3.IntegrityError, match=f"ck_{HOUSEHOLD}_{check}"):
        insert_household(at_0005, **change)


# ----------------------------------------------------------------------------- policy tables
def test_one_active_child_policy_and_one_active_override_per_device(at_0005: Path) -> None:
    parent_id, _ = a_parent_and_child(at_0005)
    with connect(at_0005) as db:
        child_id, device_id = fresh_child_and_device(db, parent_id)
        add_policy(db, parent_id, child_id)
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            add_policy(db, parent_id, child_id)
        add_policy(db, parent_id, child_id, retired_at=RUN_AT)  # a retired one may coexist
        add_policy(db, parent_id, child_id, scope="DEVICE", device_id=device_id)
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            add_policy(db, parent_id, child_id, scope="DEVICE", device_id=device_id)
        with pytest.raises(sqlite3.IntegrityError, match="ck_policies_scope_device"):
            add_policy(
                db, parent_id, child_id, scope="CHILD", device_id=device_id, retired_at=RUN_AT
            )
        with pytest.raises(sqlite3.IntegrityError, match="ck_policies_scope_device"):
            add_policy(db, parent_id, child_id, scope="DEVICE", retired_at=RUN_AT)
        with pytest.raises(sqlite3.IntegrityError, match="ck_policies_current_version"):
            add_policy(db, parent_id, child_id, current_version=0, retired_at=RUN_AT)


def test_a_policy_cannot_point_at_another_households_child(at_0005: Path) -> None:
    with connect(at_0005) as db:
        (mine, theirs) = db.execute(
            "SELECT DISTINCT parent_id FROM children WHERE deleted_at IS NULL"
        ).fetchall()
        their_child, _ = fresh_child_and_device(db, theirs[0])
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            add_policy(db, mine[0], their_child)


@pytest.mark.parametrize(
    ("change", "check"),
    [
        ({"weekday_quota_min": 1441}, "weekday_quota_min"),
        ({"weekend_quota_min": -1}, "weekend_quota_min"),
        ({"schedule_slots": DEFAULT_DAY * 6}, "schedule_slots"),
        ({"schedule_slots": DEFAULT_DAY * 6 + "2" * 48}, "schedule_slots"),
    ],
)
def test_the_version_checks_reject_bad_content(
    at_0005: Path, change: dict[str, Any], check: str
) -> None:
    parent_id, _ = a_parent_and_child(at_0005)
    with connect(at_0005) as db:
        child_id, _ = fresh_child_and_device(db, parent_id)
        policy_id = add_policy(db, parent_id, child_id)
        with pytest.raises(sqlite3.IntegrityError, match=f"ck_policy_versions_{check}"):
            add_version(db, policy_id, **change)


def test_policy_versions_are_immutable(at_0005: Path) -> None:
    parent_id, _ = a_parent_and_child(at_0005)
    with connect(at_0005) as db:
        child_id, _ = fresh_child_and_device(db, parent_id)
        policy_id = add_policy(db, parent_id, child_id)
        add_version(db, policy_id)
        mine = "FROM policy_versions WHERE policy_id = ?"
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("UPDATE policy_versions SET weekday_quota_min = 0")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute(f"DELETE {mine}", (policy_id,))
        # Only PURGING opens the delete; a disabled account is not being purged (FR-087, FR-088).
        db.execute("UPDATE users SET status = 'DISABLED' WHERE id = ?", (parent_id,))
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute(f"DELETE {mine}", (policy_id,))
        db.execute("UPDATE users SET status = 'PURGING' WHERE id = ?", (parent_id,))
        db.execute(f"DELETE {mine}", (policy_id,))
        assert db.execute(f"SELECT count(*) {mine}", (policy_id,)).fetchone()[0] == 0


def counts(db: sqlite3.Connection, child_id: str) -> tuple[int, int, int]:
    """The child's policies, their versions and its devices' policy states."""
    return db.execute(
        "SELECT (SELECT count(*) FROM policies WHERE child_id = :c),"
        " (SELECT count(*) FROM policy_versions v JOIN policies p ON p.id = v.policy_id"
        "  WHERE p.child_id = :c),"
        " (SELECT count(*) FROM device_policy_state s JOIN devices d ON d.id = s.device_id"
        "  WHERE d.child_id = :c)",
        {"c": child_id},
    ).fetchone()  # type: ignore[no-any-return]


def with_override(db: sqlite3.Connection, path: Path) -> tuple[str, str, str]:
    """A child policy and a revoked device's override, one version each, and its device state."""
    parent_id, _ = a_parent_and_child(path)
    child_id, device_id = fresh_child_and_device(db, parent_id)
    add_version(db, add_policy(db, parent_id, child_id))
    override = add_policy(db, parent_id, child_id, scope="DEVICE", device_id=device_id)
    add_version(db, override)
    db.execute(
        "INSERT INTO device_policy_state (device_id, policy_id, policy_version,"
        " effective_revision, classification_revision, exemption_revision, updated_at)"
        " VALUES (?, ?, 1, 1, 0, 1, ?)",
        (device_id, override, RUN_AT),
    )
    db.execute(
        "UPDATE devices SET status = 'REVOKED', revoked_at = ? WHERE id = ?", (RUN_AT, device_id)
    )
    return parent_id, child_id, device_id


def test_the_device_purge_takes_its_override_with_it(at_0005: Path) -> None:
    """purge_removed_devices deletes the device row; the override and its versions go with it
    through the cascade, and the child policy stays (FR-021a; devices/application/purge.py)."""
    with connect(at_0005) as db:
        _, child_id, device_id = with_override(db, at_0005)
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("DELETE FROM policy_versions")  # never on their own
        db.execute("DELETE FROM devices WHERE id = ?", (device_id,))
        assert counts(db, child_id) == (1, 1, 0)


def test_the_child_purge_takes_every_policy_with_it(at_0005: Path) -> None:
    """purge_deleted_children deletes the child row, with its devices, policies and versions."""
    with connect(at_0005) as db:
        _, child_id, _ = with_override(db, at_0005)
        assert counts(db, child_id) == (2, 2, 1)
        db.execute("DELETE FROM children WHERE id = ?", (child_id,))
        assert counts(db, child_id) == (0, 0, 0)


def test_device_policy_state_keeps_its_governing_policy(at_0005: Path) -> None:
    parent_id, _ = a_parent_and_child(at_0005)
    with connect(at_0005) as db:
        child_id, device_id = fresh_child_and_device(db, parent_id)
        policy_id = add_policy(db, parent_id, child_id)
        db.execute(
            "INSERT INTO device_policy_state (device_id, policy_id, policy_version,"
            " effective_revision, classification_revision, exemption_revision, updated_at)"
            " VALUES (?, ?, 1, 1, 0, 1, ?)",
            (device_id, policy_id, RUN_AT),
        )
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.execute("DELETE FROM policies WHERE id = ?", (policy_id,))  # RESTRICT
        with pytest.raises(
            sqlite3.IntegrityError, match="ck_device_policy_state_effective_revision"
        ):
            db.execute("UPDATE device_policy_state SET effective_revision = 0")


# ----------------------------------------------------------------------- downgrade (local only)
def test_downgrade_restores_the_exact_0004_schema_and_rows_then_reupgrades(
    at_0004: Path, settings: Settings
) -> None:
    rows = household_values(at_0004)
    chains = verify_all_chains(settings, at_0004)
    sql = {t: table_sql(at_0004, t) for t in (HOUSEHOLD, POLICY_AUDIT)}
    objects = {t: schema_objects(at_0004, t) for t in (HOUSEHOLD, POLICY_AUDIT)}

    migrate(at_0004, "0005")
    downgrade(at_0004, "0004")

    assert revision(at_0004) == "0004"
    for table in (HOUSEHOLD, POLICY_AUDIT):
        assert table_sql(at_0004, table) == sql[table]
        assert schema_objects(at_0004, table) == objects[table]
    for table in NEW_TABLES:
        assert table_sql(at_0004, table) is None
    assert household_values(at_0004) == rows

    migrate(at_0004, "0005")
    assert household_values(at_0004) == rows
    assert verify_all_chains(settings, at_0004) == chains


@pytest.mark.parametrize("writer", ["household-v3", "policy-audit"])
def test_downgrade_refuses_while_0004_cannot_hold_an_audit_entry(
    at_0005: Path, writer: str
) -> None:
    """A version-3 household entry or any policy audit entry would be lost or invalid at 0004."""
    if writer == "household-v3":
        insert_household(at_0005)
    else:
        insert_policy_audit(at_0005)
    sql = table_sql(at_0005, HOUSEHOLD)

    with pytest.raises(Exception, match="0005"):
        downgrade(at_0005, "0004")

    assert revision(at_0005) == "0005"
    assert table_sql(at_0005, HOUSEHOLD) == sql
    assert table_sql(at_0005, "policies") is not None
