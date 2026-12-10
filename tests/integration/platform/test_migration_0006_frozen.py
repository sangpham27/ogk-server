"""Pins on migration ``0006_seed_classification`` (task T336; research R-50, R-51).

A migration never imports application code or reads a file that may change, so 0006 carries
frozen copies; these tests pin each copy to its source:

- the embedded entries and dataset version equal ``data/classification/v1/domains.json``;
- the frozen policy-chain hash formula equals the audit module's formula (hash version 1);
- the migration imports nothing from ``ogk``.
"""

from __future__ import annotations

import ast
import datetime as dt
import importlib.util
import json
import uuid
from pathlib import Path
from types import ModuleType

import pytest

from ogk.modules.audit.domain.records import PolicyAuditRecord
from ogk.shared.domain.value_objects import UtcInstant

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-104", "FR-107", "SC-020")]

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "migrations/versions/0006_seed_classification.py"
DATASET = ROOT / "data/classification/v1/domains.json"


def migration_0006() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0006_seed_classification", MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_embedded_entries_equal_the_dataset_file() -> None:
    shipped = json.loads(DATASET.read_text(encoding="utf-8"))
    module = migration_0006()
    assert shipped["version"] == module.DATASET_VERSION
    assert tuple((e["domain"], e["category"]) for e in shipped["entries"]) == module.ENTRIES


def test_the_frozen_hash_formula_equals_the_audit_modules_formula_1() -> None:
    at = dt.datetime(2026, 12, 10, 8, 0, tzinfo=dt.UTC)
    stamp = at.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    record = PolicyAuditRecord(
        id=uuid.uuid4(),
        parent_id=uuid.uuid4(),
        seq=3,
        child_id=uuid.uuid4(),
        policy_id=uuid.uuid4(),
        device_id=None,
        action="DATASET_CHANGED",
        policy_version=None,
        actor_user_id=None,
        actor_role="SYSTEM",
        occurred_at=UtcInstant(at),
        source_ip=None,
        previous_value=None,
        new_value='{"dataset":"classification"}',
        prev_hash=bytes(range(32)),
        origin="migration:0006_seed_classification",
        origin_run_at=UtcInstant(at),
        hash_version=1,
        created_at=UtcInstant(at),
    )
    fields = {
        **record.hash_fields(),
        "occurred_at": stamp,
        "origin_run_at": stamp,
        "created_at": stamp,
    }
    assert record.hash_fields() == fields  # the audit module writes the same timestamp format
    assert migration_0006()._policy_record_hash(record.prev_hash, fields) == record.computed_hash()


def test_the_migration_imports_nothing_from_ogk() -> None:
    tree = ast.parse(MIGRATION.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert not {name for name in imported if name == "ogk" or name.startswith("ogk.")}
