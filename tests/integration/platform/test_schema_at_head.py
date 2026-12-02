"""Schema at migration head (tasks T052; data-model.md §4, §6; findings M2).

Extend ``EXPECTED`` whenever a migration task lands (T066, T088, T107, T135, T146, T161). A table
rebuild that silently drops a trigger or constraint fails here.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-074", "NFR-010")]

EXPECTED: dict[str, dict[str, Any]] = {
    "users": {
        "checks": {"ck_users_role", "ck_users_status", "ck_users_failed_login_count"},
        "unique": [{"email_index"}],
        "fks": {("created_by_user_id", "users", "SET NULL")},
        "triggers": set(),
    },
    "sessions": {
        "checks": {"ck_sessions_expires_after_created"},
        "unique": [{"token_hash"}],
        "fks": {("user_id", "users", "CASCADE")},
        "triggers": set(),
    },
    "security_events": {
        "checks": set(),
        "unique": [],
        "fks": {("user_id", "users", "SET NULL")},
        "triggers": {"security_events_pseudonymize_only", "security_events_retention_only"},
    },
    "admin_audit_records": {
        "checks": {"ck_admin_audit_records_action"},
        "unique": [],
        "fks": set(),
        "triggers": {"admin_audit_records_no_update", "admin_audit_records_retention_only"},
    },
    "policy_audit_records": {
        "checks": {
            "ck_policy_audit_records_action",
            "ck_policy_audit_records_actor_role",
            "ck_policy_audit_records_actor_has_source_ip",
        },
        "unique": [{"parent_id", "seq"}],
        "fks": {("parent_id", "users", "CASCADE")},
        "triggers": {"policy_audit_records_no_update", "policy_audit_records_no_delete"},
    },
    "job_leases": {"checks": set(), "unique": [], "fks": set(), "triggers": set()},
    # 0002 (T066)
    "children": {
        "checks": {"ck_children_age_band"},
        "unique": [{"id", "parent_id"}, {"parent_id", "idempotency_key"}],
        "fks": {("parent_id", "users", "CASCADE")},
        "triggers": set(),
        "columns": {"created_at", "deleted_at"},  # soft delete (FR-079a, T261)
    },
    # 0002 amended (T261; FR-073a, R-14)
    "household_audit_records": {
        "checks": {"ck_household_audit_records_action", "ck_household_audit_records_target_type"},
        "unique": [{"parent_id", "seq"}],
        "fks": {("parent_id", "users", "CASCADE")},
        "triggers": {"household_audit_records_no_update", "household_audit_records_no_delete"},
    },
}

# Columns added to tables created by an earlier revision (T261).
EXPECTED["sessions"]["columns"] = {"last_used_at"}
EXPECTED["sessions"]["not_null"] = {"last_used_at"}


@pytest.fixture
def db(migrated_db: Path) -> Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(migrated_db)) as connection:
        yield connection


@pytest.mark.parametrize("table", sorted(EXPECTED))
def test_table_constraints_and_triggers_exist(db: sqlite3.Connection, table: str) -> None:
    expected = EXPECTED[table]
    sql = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    assert sql is not None, f"table {table} missing at head"
    for check in expected["checks"]:
        assert f"CONSTRAINT {check} CHECK" in sql[0], f"{table}: missing CHECK {check}"
    uniques = []
    for _, name, unique, *_ in db.execute(f"PRAGMA index_list('{table}')"):
        if unique:
            uniques.append({row[2] for row in db.execute(f"PRAGMA index_info('{name}')")})
    for cols in expected["unique"]:
        assert cols in uniques, f"{table}: missing UNIQUE {cols}"
    fks = {(row[3], row[2], row[6]) for row in db.execute(f"PRAGMA foreign_key_list('{table}')")}
    assert expected["fks"] <= fks, f"{table}: FKs {fks}"
    triggers = {
        r[0]
        for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name=?", (table,)
        )
    }
    assert expected["triggers"] <= triggers, f"{table}: triggers {triggers}"
    columns = {row[1]: row for row in db.execute(f"PRAGMA table_info('{table}')")}
    missing = expected.get("columns", set()) - set(columns)
    assert not missing, f"{table}: missing columns {missing}"
    nullable = {name for name in expected.get("not_null", set()) if not columns[name][3]}
    assert not nullable, f"{table}: columns must be NOT NULL: {nullable}"


def test_foreign_key_check_is_clean(db: sqlite3.Connection) -> None:
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
