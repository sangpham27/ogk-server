"""The default-policy backfill, the last step of migration 0005 (tasks T310; US3.2; FR-090, SC-017;
R-40, R-41).

On a 0004 database with households, children, devices and US1 and US2 audit chains:

- every live child gets exactly one child-scope policy, version 1 of the default profile; a
  deletion-pending child gets none; no ``device_policy_state`` row is created (it is lazy);
- each backfilled policy has one ``POLICY_CREATED`` record in ``policy_audit_records``: actor
  ``SYSTEM``, no source address, origin ``migration:0005_policies`` with its run time, the full
  content as ``new_value``, chained per household with the R-40 formula (the migration keeps a
  frozen copy; the application's verification is the cross-check);
- ``ogk audit verify``: household counts as before the upgrade, the policy chain holds one record
  per live child, 0 breaks on both;
- the household chain is untouched, and running the backfill again creates nothing;
- the frozen default in the migration equals the domain default (T309 values);
- the downgrade accepts the backfill's own records (a local throwaway database only) and the
  re-upgrade backfills again.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import shutil
import sqlite3
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from ogk import cli
from ogk.modules.audit.domain.records import HouseholdAuditRecord
from ogk.modules.audit.infrastructure.store import HOUSEHOLD_IP_AAD
from ogk.modules.policies.domain.canonical import canonical_json
from ogk.modules.policies.domain.default_profile import DEFAULT_PROFILE
from ogk.platform.config import Settings
from ogk.platform.db.engine import create_db_engine
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.value_objects import UtcInstant
from tests._support.db import downgrade, migrate
from tests.integration.platform.test_migration_0003 import (
    ISO,
    T0,
    add_household_chain,
    add_parent,
    connect,
    revision,
    schema_objects,
    table_sql,
    verify_all_chains,
)
from tests.integration.platform.test_migration_0005 import add_child, add_device

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-090", "SC-017", "FR-100")]

ROOT = Path(__file__).resolve().parents[3]
ORIGIN = "migration:0005_policies"
DAY = "000000000000111111111111111111111111111111110000"
DECIDED = {
    "weekday_quota_min": 120,
    "weekend_quota_min": 180,
    "schedule_slots": DAY * 7,
    "safesearch_enabled": True,
    "categories": {
        "EDUCATION": "ALLOW",
        "ENTERTAINMENT": "ALLOW",
        "SOCIAL_NETWORKING": "ALLOW",
        "GAMING": "ALLOW",
        "AGE_INAPPROPRIATE": "BLOCK",
        "UNCLASSIFIED": "ALLOW",
    },
    "applications": [],
    "domains": [],
}
HOUSEHOLD_COLUMNS_0004 = (
    "id, parent_id, seq, action, target_type, target_id, actor_type, actor_user_id,"
    " actor_device_id, occurred_at, source_ip_enc, previous_value, new_value, prev_hash,"
    " record_hash, hash_version"
)


def migration_0005() -> ModuleType:
    path = ROOT / "migrations/versions/0005_policies.py"
    spec = importlib.util.spec_from_file_location("migration_0005_policies", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ----------------------------------------------------------------------------- the 0004 copy
@pytest.fixture
def cipher(settings: Settings) -> FieldCipher:
    return FieldCipher(settings.data_key_bytes(), settings.active_data_key_id)


def add_device_entry(
    db: sqlite3.Connection, cipher: FieldCipher, parent_id: uuid.UUID, device_id: str
) -> None:
    """A US2 ``DEVICE_ENROLLED`` entry (actor DEVICE, hash version 2), chained after the last."""
    seq, prev = db.execute(
        "SELECT seq, record_hash FROM household_audit_records WHERE parent_id = ?"
        " ORDER BY seq DESC LIMIT 1",
        (str(parent_id),),
    ).fetchone()
    record = HouseholdAuditRecord(
        id=uuid.uuid4(),
        parent_id=parent_id,
        seq=seq + 1,
        action="DEVICE_ENROLLED",
        target_type="DEVICE",
        target_id=uuid.UUID(device_id),
        actor_type="DEVICE",
        actor_user_id=None,
        actor_device_id=uuid.UUID(device_id),
        occurred_at=UtcInstant(T0 + dt.timedelta(hours=1)),
        source_ip="198.51.100.7",
        previous_value=None,
        new_value=json.dumps({"name": "[changed]"}),
        prev_hash=prev,
        hash_version=2,
    )
    db.execute(
        f"INSERT INTO household_audit_records ({HOUSEHOLD_COLUMNS_0004})"  # noqa: S608
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            str(record.id),
            str(parent_id),
            record.seq,
            record.action,
            record.target_type,
            str(record.target_id),
            record.actor_type,
            None,
            device_id,
            record.occurred_at.value.strftime(ISO),
            cipher.encrypt(record.source_ip or "", aad=HOUSEHOLD_IP_AAD),
            None,
            record.new_value,
            prev,
            record.computed_hash(),
            2,
        ),
    )


@pytest.fixture
def at_0004(tmp_path: Path, cipher: FieldCipher, settings: Settings) -> Path:
    """Three households at 0004, every chain valid: the first with two live children (one with
    a device and its US2 entry) and a deletion-pending one; the second with one live child; the
    third with no child at all."""
    original = tmp_path / "original" / "ogk.sqlite3"
    original.parent.mkdir()
    migrate(original, "0002")
    parents = [uuid.uuid4() for _ in range(3)]
    with connect(original) as db:
        for parent_id, count in zip(parents, (4, 2, 3), strict=True):
            add_parent(db, parent_id)
            add_household_chain(db, cipher, parent_id, count)
    migrate(original, "0004")
    with connect(original) as db:
        first, second, _ = parents
        child = add_child(db, first)
        add_device_entry(db, cipher, first, add_device(db, first, child))
        add_child(db, first)
        add_child(db, first, deleted=True)
        add_child(db, second)
    settings.database_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(original, settings.database_file)
    return settings.database_file


def live_children(path: Path) -> list[tuple[str, str]]:
    with connect(path) as db:
        rows = db.execute(
            "SELECT parent_id, id FROM children WHERE deleted_at IS NULL ORDER BY parent_id, id"
        ).fetchall()
    return [(str(p), str(c)) for p, c in rows]


def household_rows(path: Path) -> list[tuple[Any, ...]]:
    with connect(path) as db:
        return db.execute(
            f"SELECT {HOUSEHOLD_COLUMNS_0004} FROM household_audit_records ORDER BY rowid"  # noqa: S608
        ).fetchall()


def counts(path: Path) -> dict[str, int]:
    tables = (
        "policies",
        "policy_versions",
        "policy_category_settings",
        "policy_app_rules",
        "policy_domain_rules",
        "policy_audit_records",
        "device_policy_state",
        "household_audit_records",
    )
    with connect(path) as db:
        return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}  # noqa: S608


# ----------------------------------------------------------------------------- policies
def test_the_fixture_chains_verify_at_0004(at_0004: Path, settings: Settings) -> None:
    assert revision(at_0004) == "0004"
    assert verify_all_chains(settings, at_0004) == [True, True, True]


@pytest.mark.req("FR-034")
def test_every_live_child_gets_one_default_v1(at_0004: Path) -> None:
    """US4.4 regression (delivered by US3): a backfilled child gets the default profile."""
    deleted = at_0004_deleted_child(at_0004)
    migrate(at_0004)
    expected_hash = hashlib.sha256(canonical_json(DECIDED)).digest()
    with connect(at_0004) as db:
        policies = db.execute(
            "SELECT p.parent_id, p.child_id, p.scope, p.device_id, p.current_version,"
            " p.retired_at, v.version, v.weekday_quota_min, v.weekend_quota_min,"
            " v.schedule_slots, v.safesearch_enabled, v.content_hash, v.created_by_user_id,"
            " v.id FROM policies p JOIN policy_versions v ON v.policy_id = p.id"
            " ORDER BY p.parent_id, p.child_id"
        ).fetchall()
        categories = {
            version_id: dict(
                db.execute(
                    "SELECT category_code, action FROM policy_category_settings"
                    " WHERE policy_version_id = ?",
                    (version_id,),
                ).fetchall()
            )
            for *_, version_id in policies
        }
    assert [(str(p[0]), str(p[1])) for p in policies] == live_children(at_0004)
    assert deleted not in {str(p[1]) for p in policies}
    for row in policies:
        assert row[2:13] == ("CHILD", None, 1, None, 1, 120, 180, DAY * 7, 1, expected_hash, None)
        assert categories[row[13]] == DECIDED["categories"]
    assert counts(at_0004)["policy_app_rules"] == 0
    assert counts(at_0004)["policy_domain_rules"] == 0


def at_0004_deleted_child(path: Path) -> str:
    with connect(path) as db:
        return str(db.execute("SELECT id FROM children WHERE deleted_at IS NOT NULL").fetchone()[0])


def test_no_device_policy_state_row_is_created(at_0004: Path) -> None:
    migrate(at_0004)
    assert counts(at_0004)["device_policy_state"] == 0


# ----------------------------------------------------------------------------- audit records
def test_each_policy_has_one_system_record_chained_per_household(at_0004: Path) -> None:
    migrate(at_0004)
    with connect(at_0004) as db:
        records = db.execute(
            "SELECT parent_id, seq, child_id, policy_id, device_id, action, policy_version,"
            " actor_user_id, actor_role, source_ip_enc, origin, origin_run_at, occurred_at,"
            " created_at, previous_value, new_value, hash_version"
            " FROM policy_audit_records ORDER BY parent_id, seq"
        ).fetchall()
        policy_of = dict(db.execute("SELECT child_id, id FROM policies").fetchall())
    children = live_children(at_0004)
    assert sorted((str(r[0]), str(r[2])) for r in records) == children
    by_parent: dict[str, list[int]] = {}
    for r in records:
        by_parent.setdefault(str(r[0]), []).append(r[1])
        assert r[3] == policy_of[r[2]]
        assert r[4:11] == (None, "POLICY_CREATED", 1, None, "SYSTEM", None, ORIGIN)
        assert r[11] == r[12] == r[13]  # origin_run_at = occurred_at = created_at: the run time
        assert r[14] is None
        assert r[15] == canonical_json(DECIDED).decode("utf-8")
        assert r[16] == 1
    assert all(seqs == list(range(1, len(seqs) + 1)) for seqs in by_parent.values())
    assert len({r[11] for r in records}) == 1  # one run, one time


def test_the_household_chain_is_untouched(at_0004: Path, settings: Settings) -> None:
    rows = household_rows(at_0004)
    migrate(at_0004)
    assert household_rows(at_0004) == rows
    with connect(at_0004) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM household_audit_records WHERE hash_version = 3"
            ).fetchone()[0]
            == 0
        )
    assert verify_all_chains(settings, at_0004) == [True, True, True]


@pytest.fixture
def environment(settings: Settings, _session_keys: dict[str, str], monkeypatch: Any) -> Settings:
    monkeypatch.setenv("OGK_ENV", "testing")
    monkeypatch.setenv("OGK_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("OGK_CONSENT_TEXT_VERSION", "v1")
    for name, value in _session_keys.items():
        monkeypatch.setenv(name, value)
    return settings


def test_ogk_audit_verify_reports_both_chains_with_0_breaks(
    environment: Settings, at_0004: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with connect(at_0004) as db:
        households, records = db.execute(
            "SELECT count(DISTINCT parent_id), count(*) FROM household_audit_records"
        ).fetchone()
    children = live_children(at_0004)
    migrate(at_0004)

    status = cli.cmd_audit_verify(argparse.Namespace())
    output = capsys.readouterr().out.strip()

    assert status == 0, output
    assert output.splitlines() == [
        f"household audit: households checked: {households}, records checked: {records}, breaks: 0",
        f"policy audit: households checked: {len({p for p, _ in children})},"
        f" records checked: {len(children)}, breaks: 0",
    ]


# ----------------------------------------------------------------------------- idempotence
def run_backfill(path: Path, run_at: dt.datetime) -> int:
    engine = create_db_engine(path)
    try:
        with engine.begin() as connection:
            created: int = migration_0005().backfill_default_policies(connection, run_at)
    finally:
        engine.dispose()
    return created


def test_running_the_backfill_again_creates_nothing(at_0004: Path) -> None:
    migrate(at_0004)
    before = counts(at_0004)
    with connect(at_0004) as db:
        audit = db.execute("SELECT * FROM policy_audit_records ORDER BY rowid").fetchall()

    assert run_backfill(at_0004, T0 + dt.timedelta(days=1)) == 0

    assert counts(at_0004) == before
    with connect(at_0004) as db:
        assert db.execute("SELECT * FROM policy_audit_records ORDER BY rowid").fetchall() == audit


def test_a_second_run_backfills_only_a_child_without_a_policy(
    at_0004: Path, settings: Settings
) -> None:
    """``WHERE NOT EXISTS`` per child: a child added since gets its policy, chained after the
    household's existing records."""
    migrate(at_0004)
    parent_id = live_children(at_0004)[0][0]
    with connect(at_0004) as db:
        child_id = add_child(db, uuid.UUID(parent_id))
        last = db.execute(
            "SELECT max(seq) FROM policy_audit_records WHERE parent_id = ?", (parent_id,)
        ).fetchone()[0]
    before = counts(at_0004)

    assert run_backfill(at_0004, T0 + dt.timedelta(days=1)) == 1

    after = counts(at_0004)
    assert after["policies"] == before["policies"] + 1
    assert after["policy_audit_records"] == before["policy_audit_records"] + 1
    with connect(at_0004) as db:
        seq = db.execute(
            "SELECT seq FROM policy_audit_records WHERE child_id = ?", (child_id,)
        ).fetchone()[0]
    assert seq == last + 1


def test_the_backfill_needs_no_key(at_0004: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "OGK_DATA_KEYS",
        "OGK_ACTIVE_DATA_KEY_ID",
        "OGK_INDEX_KEY",
        "OGK_POLICY_SIGNING_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    migrate(at_0004)
    assert counts(at_0004)["policies"] == len(live_children(at_0004))


# ----------------------------------------------------------------------------- frozen default
def test_the_frozen_default_equals_the_domain_default_and_the_decided_values() -> None:
    frozen = migration_0005().DEFAULT_CONTENT
    assert frozen == DECIDED
    assert DEFAULT_PROFILE.to_dict() == DECIDED


# ----------------------------------------------------------------------------- downgrade
def test_the_downgrade_accepts_the_backfill_records_and_reupgrades(
    at_0004: Path, settings: Settings
) -> None:
    rows = household_rows(at_0004)
    sql = table_sql(at_0004, "policy_audit_records")
    objects = schema_objects(at_0004, "policy_audit_records")

    migrate(at_0004, "0005")
    downgrade(at_0004, "0004")

    assert revision(at_0004) == "0004"
    assert table_sql(at_0004, "policy_audit_records") == sql
    assert schema_objects(at_0004, "policy_audit_records") == objects
    assert table_sql(at_0004, "policies") is None
    assert household_rows(at_0004) == rows

    migrate(at_0004)
    assert counts(at_0004)["policies"] == len(live_children(at_0004))
    assert verify_all_chains(settings, at_0004) == [True, True, True]
