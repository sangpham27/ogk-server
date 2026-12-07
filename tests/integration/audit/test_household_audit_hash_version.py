"""Household audit hash versions (tasks T287, T304; research R-14, R-39; FR-022a, FR-074).

Version 1 is the US1 formula: it covers ``actor_user_id`` but not ``actor_type`` or
``actor_device_id``. It stays valid for the rows written before 0003, which are all PARENT
entries. Version 2 (rows from 0003 to 0005) also covers ``actor_type``, ``actor_user_id`` and
``actor_device_id``: rewriting who acted breaks the chain, for parent entries too. Every new entry
is version 3, which also covers ``origin`` and ``origin_run_at``
(test_audit_origin_and_policy_chain.py).

The append-only trigger is dropped in these tests only to simulate tampering with the file.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.audit.domain.records import HouseholdAuditRecord, to_json_text
from ogk.modules.audit.infrastructure.store import HOUSEHOLD_IP_AAD
from ogk.shared.domain.value_objects import UtcInstant
from tests._support.accounts import (
    Session,
    active_parent,
    bootstrap_admin,
    create_child,
    sign_in,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-022a", "FR-074")]
ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


@pytest.fixture
def parent(business_app: Any, bclient: TestClient) -> Session:
    account = bootstrap_admin(business_app)
    admin = sign_in(business_app, account.email, account.password)
    created = active_parent(business_app, bclient, admin, "chain@example.test")
    session = sign_in(business_app, created.email, created.password)
    assert create_child(bclient, session).status_code == 201
    return session


@pytest.fixture
def db(migrated_db: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(migrated_db, isolation_level=None)
    try:
        yield connection
    finally:
        connection.close()


def verifies(app: Any, parent_id: uuid.UUID) -> bool:
    container = app.state.container
    result: bool = container.uow.run(
        lambda uow: container.business.audit.verify_household_chain(uow, parent_id), write=False
    )
    return result


def tamper(db: sqlite3.Connection, statement: str, *params: Any) -> None:
    db.execute("DROP TRIGGER IF EXISTS household_audit_records_no_update")
    db.execute(statement, params)


def append_device_entry(app: Any, db: sqlite3.Connection, parent_id: uuid.UUID) -> str:
    """A version-2 DEVICE entry, hashed by the domain exactly as the recorder will (T289)."""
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
        target_id=uuid.uuid4(),
        actor_type="DEVICE",
        actor_user_id=None,
        actor_device_id=uuid.uuid4(),
        occurred_at=UtcInstant(dt.datetime(2026, 11, 29, 9, 0, tzinfo=dt.UTC)),
        source_ip="203.0.113.50",
        previous_value=None,
        new_value=to_json_text({"name": "[changed]", "status": "ACTIVE"}),
        prev_hash=prev,
        hash_version=2,
    )
    cipher = app.state.container.business.cipher
    db.execute(
        "INSERT INTO household_audit_records (id, parent_id, seq, action, target_type, target_id,"
        " actor_type, actor_user_id, actor_device_id, occurred_at, source_ip_enc, previous_value,"
        " new_value, prev_hash, record_hash, hash_version) VALUES"
        " (?, ?, ?, ?, ?, ?, 'DEVICE', NULL, ?, ?, ?, NULL, ?, ?, ?, 2)",
        (
            str(record.id),
            str(parent_id),
            record.seq,
            record.action,
            record.target_type,
            str(record.target_id),
            str(record.actor_device_id),
            record.occurred_at.value.strftime(ISO),
            cipher.encrypt("203.0.113.50", aad=HOUSEHOLD_IP_AAD),
            record.new_value,
            record.prev_hash,
            record.computed_hash(),
        ),
    )
    return str(record.id)


def test_new_entries_use_version_3_and_verify(
    business_app: Any, parent: Session, db: sqlite3.Connection
) -> None:
    versions = db.execute(
        "SELECT DISTINCT hash_version FROM household_audit_records WHERE parent_id = ?",
        (str(parent.user_id),),
    ).fetchall()
    assert versions == [(3,)]
    assert verifies(business_app, parent.user_id)


def test_a_parent_entry_rewritten_as_a_device_entry_breaks_the_chain(
    business_app: Any, parent: Session, db: sqlite3.Connection
) -> None:
    tamper(
        db,
        "UPDATE household_audit_records SET actor_type = 'DEVICE', actor_user_id = NULL,"
        " actor_device_id = ? WHERE parent_id = ? AND seq = 1",
        str(uuid.uuid4()),
        str(parent.user_id),
    )
    assert not verifies(business_app, parent.user_id)


def test_a_device_entry_with_another_device_breaks_the_chain(
    business_app: Any, parent: Session, db: sqlite3.Connection
) -> None:
    entry = append_device_entry(business_app, db, parent.user_id)
    assert verifies(business_app, parent.user_id)
    tamper(
        db,
        "UPDATE household_audit_records SET actor_device_id = ? WHERE id = ?",
        str(uuid.uuid4()),
        entry,
    )
    assert not verifies(business_app, parent.user_id)


def test_relabelling_a_new_entry_as_version_1_breaks_the_chain(
    business_app: Any, parent: Session, db: sqlite3.Connection
) -> None:
    tamper(
        db,
        "UPDATE household_audit_records SET hash_version = 1 WHERE parent_id = ? AND seq = 1",
        str(parent.user_id),
    )
    assert not verifies(business_app, parent.user_id)


def test_the_version_1_formula_is_unchanged() -> None:
    """Rows from before 0003 were hashed with exactly these fields; they must keep verifying."""
    record = HouseholdAuditRecord(
        id=uuid.UUID(int=1),
        parent_id=uuid.UUID(int=2),
        seq=1,
        action="CHILD_CREATED",
        target_type="CHILD",
        target_id=uuid.UUID(int=3),
        actor_type="PARENT",
        actor_user_id=uuid.UUID(int=2),
        actor_device_id=None,
        occurred_at=UtcInstant(dt.datetime(2026, 11, 29, 8, 0, tzinfo=dt.UTC)),
        source_ip="203.0.113.1",
        previous_value=None,
        new_value=None,
        prev_hash=bytes(32),
        hash_version=1,
    )
    assert set(record.hash_fields()) == {
        "id",
        "parent_id",
        "seq",
        "action",
        "target_type",
        "target_id",
        "actor_user_id",
        "occurred_at",
        "source_ip",
        "previous_value",
        "new_value",
    }
    v2 = HouseholdAuditRecord(**{**_fields(record), "hash_version": 2})
    assert set(v2.hash_fields()) == set(record.hash_fields()) | {"actor_type", "actor_device_id"}
    assert v2.computed_hash() != record.computed_hash()


def _fields(record: HouseholdAuditRecord) -> dict[str, Any]:
    return {name: getattr(record, name) for name in record.__dataclass_fields__}
