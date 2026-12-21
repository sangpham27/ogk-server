"""Schema at migration head (tasks T052; data-model.md §4, §6; findings M2).

Extend ``EXPECTED`` whenever a migration task lands (T066, T088, T107, T135, T146, T161,
T147). A table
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
            # 0005 rebuild (T107; R-39, R-40)
            "ck_policy_audit_records_origin",
            "ck_policy_audit_records_origin_run_at",
            "ck_policy_audit_records_hash_version",
        },
        "unique": [{"parent_id", "seq"}],
        "fks": {("parent_id", "users", "CASCADE")},
        "triggers": {"policy_audit_records_no_update", "policy_audit_records_no_delete"},
        "columns": {"origin", "origin_run_at", "hash_version"},
        "not_null": {"hash_version"},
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
    # 0002 amended (T261; FR-073a, R-14); rebuilt by 0003 for device changes (T283; FR-022a)
    "household_audit_records": {
        "checks": {
            "ck_household_audit_records_action",
            "ck_household_audit_records_target_type",
            "ck_household_audit_records_actor_type",
            "ck_household_audit_records_actor_identity",
            "ck_household_audit_records_actor_has_source_ip",
            "ck_household_audit_records_hash_version",
            "ck_household_audit_records_hash_version_1_is_parent",
            # 0005 rebuild (T107; R-39): version-3 origin rules
            "ck_household_audit_records_origin",
            "ck_household_audit_records_origin_run_at",
        },
        "unique": [{"parent_id", "seq"}],
        "fks": {("parent_id", "users", "CASCADE")},
        "triggers": {"household_audit_records_no_update", "household_audit_records_no_delete"},
        "columns": {"actor_type", "actor_device_id", "hash_version", "origin", "origin_run_at"},
        "not_null": {"actor_type", "hash_version"},
    },
    # 0003 (T088, T283; data-model.md §3.3)
    "enrollment_codes": {
        "checks": {"ck_enrollment_codes_expires_after_created"},
        "unique": [{"code_hash"}],
        "fks": {
            ("child_id", "children", "CASCADE"),
            ("parent_id", "children", "CASCADE"),
            ("consumed_device_id", "devices", "SET NULL"),
        },
        "triggers": set(),
        "columns": {"consent_at", "created_at", "consent_text_version", "revoked_at"},
        "not_null": {"consent_at", "created_at", "consent_text_version"},
    },
    "devices": {
        "checks": {"ck_devices_status", "ck_devices_name_length"},
        "unique": [{"fingerprint_hmac"}],  # partial: ACTIVE devices only
        "fks": {
            ("child_id", "children", "CASCADE"),
            ("parent_id", "children", "CASCADE"),
            ("consent_by_user_id", "users", "CASCADE"),
        },
        "triggers": set(),
        "columns": {
            "consent_at",
            "consent_text_version",
            "enrolled_at",
            "revoked_at",
            "removed_at",
        },
        "not_null": {"consent_at", "consent_text_version", "enrolled_at"},
    },
    "device_credentials": {
        "checks": {"ck_device_credentials_kind", "ck_device_credentials_issued_with_on_access"},
        "unique": [{"token_hash"}],
        "fks": {
            ("device_id", "devices", "CASCADE"),
            ("replaced_by_id", "device_credentials", "SET NULL"),
            ("issued_with_id", "device_credentials", "SET NULL"),
        },
        "triggers": set(),
        # issued_with_id: an ACCESS row's REFRESH row of the same pair (grace re-issue, R-10)
        "columns": {"family_id", "used_at", "rotation_key", "revoked_at", "issued_with_id"},
    },
    "device_status": {
        "checks": {"ck_device_status_reported_state"},
        "unique": [],
        "fks": {("device_id", "devices", "CASCADE")},
        "triggers": set(),
    },
    "device_daily_usage": {
        "checks": {"ck_device_daily_usage_used_sec"},
        "unique": [],
        "fks": {("device_id", "devices", "CASCADE"), ("child_id", "children", "CASCADE")},
        "triggers": set(),
    },
    # 0005 (T107; data-model.md §3.4, §3.5)
    "domain_categories": {
        "checks": {"ck_domain_categories_code"},
        "unique": [],
        "fks": set(),
        "triggers": set(),
    },
    "domain_classifications": {
        "checks": {"ck_domain_classifications_classified"},
        "unique": [],
        "fks": {
            ("category_code", "domain_categories", "RESTRICT"),
            ("updated_by_user_id", "users", "SET NULL"),
        },
        "triggers": set(),
    },
    "exempted_resources": {
        "checks": {
            "ck_exempted_resources_kind",
            "ck_exempted_resources_purpose",
            "ck_exempted_resources_subdomains_only_for_domains",
        },
        "unique": [{"kind", "value"}],
        "fks": {("created_by_user_id", "users", "SET NULL")},
        "triggers": set(),
    },
    "system_revisions": {
        "checks": {"ck_system_revisions_name"},
        "unique": [],
        "fks": set(),
        "triggers": set(),
    },
    "policies": {
        "checks": {
            "ck_policies_scope",
            "ck_policies_scope_device",
            "ck_policies_current_version",
        },
        "unique": [{"child_id"}, {"device_id"}],  # partial: active policies only
        "fks": {
            ("child_id", "children", "CASCADE"),
            ("parent_id", "children", "CASCADE"),
            ("device_id", "devices", "CASCADE"),
        },
        "triggers": set(),
    },
    "policy_versions": {
        "checks": {
            "ck_policy_versions_weekday_quota_min",
            "ck_policy_versions_weekend_quota_min",
            "ck_policy_versions_schedule_slots",
        },
        "unique": [{"policy_id", "version"}],
        "fks": {("policy_id", "policies", "CASCADE"), ("created_by_user_id", "users", "SET NULL")},
        "triggers": {"policy_versions_no_update", "policy_versions_no_delete"},
        "not_null": {"content_hash", "created_at"},
    },
    "policy_app_rules": {
        "checks": {
            "ck_policy_app_rules_action",
            "ck_policy_app_rules_match_type",
            "ck_policy_app_rules_value",
            "ck_policy_app_rules_reason",
        },
        "unique": [{"policy_version_id", "match_type", "value"}],
        "fks": {("policy_version_id", "policy_versions", "CASCADE")},
        "triggers": set(),
    },
    "policy_domain_rules": {
        "checks": {"ck_policy_domain_rules_action", "ck_policy_domain_rules_reason"},
        "unique": [{"policy_version_id", "domain"}],
        "fks": {("policy_version_id", "policy_versions", "CASCADE")},
        "triggers": set(),
    },
    "policy_category_settings": {
        "checks": {"ck_policy_category_settings_action"},
        "unique": [],
        "fks": {
            ("policy_version_id", "policy_versions", "CASCADE"),
            ("category_code", "domain_categories", "RESTRICT"),
        },
        "triggers": set(),
    },
    "device_policy_state": {
        "checks": {"ck_device_policy_state_effective_revision"},
        "unique": [],
        "fks": {("device_id", "devices", "CASCADE"), ("policy_id", "policies", "NO ACTION")},
        "triggers": set(),
    },
    # 0007 (T146; data-model.md §3.6)
    "activity_events": {
        "checks": {
            "ck_activity_events_type",
            "ck_activity_events_duration_sec",
            "ck_activity_events_duration_only_app_stop",
            "ck_activity_events_subject_pair",
            "ck_activity_events_subject_index_length",
        },
        "unique": [],
        "fks": {
            ("device_id", "devices", "CASCADE"),
            ("child_id", "children", "CASCADE"),
            ("policy_id", "policies", "CASCADE"),
        },
        "triggers": set(),
        "columns": {"subject_enc", "subject_index"},
    },
    "event_sync_records": {
        "checks": {"ck_event_sync_records_outcome"},
        "unique": [],
        "fks": {
            ("device_id", "devices", "CASCADE"),
            ("activity_event_id", "activity_events", "SET NULL"),
        },
        "triggers": set(),
        "not_null": {"event_ts", "received_at"},
    },
}

# Columns added to tables created by an earlier revision (T261).
EXPECTED["sessions"]["columns"] = {"last_used_at"}
EXPECTED["sessions"]["not_null"] = {"last_used_at"}
# 0003 adds the security_events.device_id FK deferred from 0001; the triggers survive the rebuild.
EXPECTED["security_events"]["fks"] = {
    ("user_id", "users", "SET NULL"),
    ("device_id", "devices", "SET NULL"),
}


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


def test_a_fingerprint_is_unique_only_among_active_devices(db: sqlite3.Connection) -> None:
    """A revoked or removed computer can enroll again as a new device (FR-021, US2.20)."""
    unique_fingerprint = [
        sql
        for (sql,) in db.execute(
            "SELECT sql FROM sqlite_master"
            " WHERE type='index' AND tbl_name='devices' AND sql IS NOT NULL"
        )
        if "UNIQUE" in sql and "fingerprint_hmac" in sql
    ]
    assert len(unique_fingerprint) == 1
    assert "WHERE status = 'ACTIVE'" in unique_fingerprint[0]


def test_foreign_key_check_is_clean(db: sqlite3.Connection) -> None:
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.req("FR-035", "SC-020")
def test_the_classification_dataset_v1_is_seeded_at_head(db: sqlite3.Connection) -> None:
    """Data at head (T135, R-50): the v1 entries, migration-loaded, and the revision 1."""
    by_category = dict(
        db.execute(
            "SELECT category_code, count(*) FROM domain_classifications"
            " WHERE updated_by_user_id IS NULL GROUP BY category_code"
        ).fetchall()
    )
    assert sum(by_category.values()) >= 200
    assert min(by_category.values()) >= 20
    assert len(by_category) == 5
    assert db.execute(
        "SELECT revision FROM system_revisions WHERE name = 'classification'"
    ).fetchone() == (1,)


# 0008 (T161; data-model.md §3.7). A function of its own, red until the migration exists, so the
# parametrized table checks above stay green meanwhile.
REMOTE_COMMANDS: dict[str, Any] = {
    "checks": {
        "ck_remote_commands_type",
        "ck_remote_commands_grant_minutes",
        "ck_remote_commands_status",
        "ck_remote_commands_origin",
        "ck_remote_commands_expires_after_created",
        "ck_remote_commands_completed_at",
        "ck_remote_commands_failure_code_value",
        "ck_remote_commands_failure_code",
        "ck_remote_commands_closed_origin_value",
        "ck_remote_commands_closed_origin",
        "ck_remote_commands_superseded_origin",
    },
    "unique": [{"device_id", "seq"}, {"issued_by_user_id", "idempotency_key"}],
    "fks": {
        ("device_id", "devices", "CASCADE"),
        ("issued_by_user_id", "users", "SET NULL"),
        ("superseded_by_id", "remote_commands", "SET NULL"),
    },
    "triggers": set(),
    "not_null": {
        "id",
        "parent_id",
        "device_id",
        "type",
        "seq",
        "status",
        "origin",
        "created_at",
        "expires_at",
    },
}


@pytest.mark.req("FR-057")
def test_remote_commands_constraints_exist_at_head(db: sqlite3.Connection) -> None:
    EXPECTED["remote_commands"] = REMOTE_COMMANDS
    try:
        test_table_constraints_and_triggers_exist(db, "remote_commands")
        checks = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='household_audit_records'"
        ).fetchone()[0]
        assert "'COMMAND_ISSUED'" in checks
    finally:
        del EXPECTED["remote_commands"]


# 0009 (T147; data-model.md §3.10 and §3.6; research R-88).
PRIVACY: dict[str, dict[str, Any]] = {
    "data_deletion_requests": {
        "checks": {
            "ck_data_deletion_requests_scope",
            "ck_data_deletion_requests_child_has_no_range",
            "ck_data_deletion_requests_range",
            "ck_data_deletion_requests_server_status",
            "ck_data_deletion_requests_server_completed_at",
        },
        "unique": [{"parent_id", "idempotency_key"}],
        "fks": {("requested_by_user_id", "users", "SET NULL")},
        "triggers": set(),
        "not_null": {"id", "parent_id", "child_id", "scope", "server_status", "created_at"},
    },
    "device_deletion_instructions": {
        "checks": {
            "ck_device_deletion_instructions_status",
            "ck_device_deletion_instructions_confirmed_at",
            "ck_device_deletion_instructions_closed_at",
        },
        "unique": [{"deletion_request_id", "device_id"}],
        "fks": {
            ("deletion_request_id", "data_deletion_requests", "CASCADE"),
            ("device_id", "devices", "CASCADE"),
        },
        "triggers": set(),
        "not_null": {"id", "deletion_request_id", "device_id", "status"},
    },
    "deletion_tombstones": {
        "checks": set(),
        "unique": [{"deletion_request_id"}],
        "fks": {("deletion_request_id", "data_deletion_requests", "SET NULL")},
        "triggers": set(),
        "not_null": {"id", "child_id", "range_end", "end_local_date", "created_at"},
    },
    "deletion_journal_state": {
        "checks": {
            "ck_deletion_journal_state_single_row",
            "ck_deletion_journal_state_applied_seq",
        },
        "unique": [],
        "fks": set(),
        "triggers": set(),
        "not_null": {"id", "applied_seq"},
    },
}


@pytest.mark.req("FR-079", "FR-082", "FR-126", "FR-129")
@pytest.mark.parametrize("table", sorted(PRIVACY))
def test_privacy_constraints_exist_at_head(db: sqlite3.Connection, table: str) -> None:
    EXPECTED[table] = PRIVACY[table]
    try:
        test_table_constraints_and_triggers_exist(db, table)
    finally:
        del EXPECTED[table]
    checks = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='household_audit_records'"
    ).fetchone()[0]
    assert "'ACTIVITY_DELETION_REQUESTED'" in checks
    assert db.execute("SELECT id, applied_seq FROM deletion_journal_state").fetchall() == [(1, 0)]


# 0010 (T431; data-model.md §3.8 and §3.7; research R-98).
CHILD_REQUESTS: dict[str, Any] = {
    "checks": {
        "ck_child_requests_type",
        "ck_child_requests_domain",
        "ck_child_requests_status",
        "ck_child_requests_decided_at",
        "ck_child_requests_decided_by_user_id",
        "ck_child_requests_decision_note",
        "ck_child_requests_executable",  # 0011 (Contract Pack v1.10.0, BLOCKED_APP)
    },
    "unique": [{"device_id", "idempotency_key"}],
    "fks": {
        ("child_id", "children", "CASCADE"),
        ("parent_id", "children", "CASCADE"),
        ("device_id", "devices", "CASCADE"),
        ("decided_by_user_id", "users", "SET NULL"),
    },
    "triggers": set(),
    "not_null": {"id", "parent_id", "child_id", "device_id", "type", "status", "created_at"},
}


@pytest.mark.req("FR-063", "FR-064", "FR-065", "FR-135")
def test_child_request_constraints_exist_at_head(db: sqlite3.Connection) -> None:
    EXPECTED["child_requests"] = CHILD_REQUESTS
    try:
        test_table_constraints_and_triggers_exist(db, "child_requests")
    finally:
        del EXPECTED["child_requests"]
    commands = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='remote_commands'"
    ).fetchone()[0]
    assert "CONSTRAINT ck_remote_commands_child_request CHECK" in commands
    fks = {(r[3], r[2], r[6]) for r in db.execute("PRAGMA foreign_key_list('remote_commands')")}
    assert ("child_request_id", "child_requests", "SET NULL") in fks
    unique = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='index'"
        " AND name='uq_remote_commands_child_request_id'"
    ).fetchone()[0]
    assert "UNIQUE" in unique
    assert "WHERE child_request_id IS NOT NULL" in unique
    checks = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='household_audit_records'"
    ).fetchone()[0]
    assert "'CHILD_REQUEST_APPROVED'" in checks
    assert "'CHILD_REQUEST_REJECTED'" in checks
