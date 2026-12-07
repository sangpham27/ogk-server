"""Audit origin and the policy chain (tasks T304; R-39, R-40; FR-100, SC-017; constitution XII).

- Household hash version 3 (every entry from migration 0005) also covers ``origin`` and
  ``origin_run_at``: altering either, or relabelling a version-3 entry as version 2, breaks the
  chain. Version-1 and version-2 entries written before 0005 still verify, in the same chain.
- The policy chain's formula (version 1) covers every column but the hashes, so no actor, origin
  or value can be rewritten without breaking the chain.

The append-only triggers are dropped in these tests only to simulate tampering with the file.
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

from ogk.modules.audit.domain.records import (
    GENESIS_HASH,
    HouseholdAuditRecord,
    PolicyAuditRecord,
    to_json_text,
)
from ogk.modules.audit.infrastructure.models import PolicyAuditRow
from ogk.modules.audit.infrastructure.store import HOUSEHOLD_IP_AAD
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.value_objects import UtcInstant
from tests._support.accounts import Session, active_parent, bootstrap_admin, create_child, sign_in

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-100", "SC-017")]

ISO = "%Y-%m-%dT%H:%M:%S.%fZ"
RUN_AT = dt.datetime(2026, 12, 7, 3, 0, tzinfo=dt.UTC)
ORIGIN = "job:test_origin"
IP = "203.0.113.9"


@pytest.fixture
def parent(business_app: Any, bclient: TestClient) -> Session:
    account = bootstrap_admin(business_app)
    admin = sign_in(business_app, account.email, account.password)
    created = active_parent(business_app, bclient, admin, "origin@example.test")
    session = sign_in(business_app, created.email, created.password)
    assert create_child(bclient, session).status_code == 201
    return session


@pytest.fixture
def db(migrated_db: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(migrated_db, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


def audit(app: Any) -> Any:
    return app.state.container.business.audit


def write(app: Any, fn: Any) -> Any:
    return app.state.container.uow.run(fn)


def household_verifies(app: Any, parent_id: uuid.UUID) -> bool:
    result: bool = app.state.container.uow.run(
        lambda uow: audit(app).verify_household_chain(uow, parent_id), write=False
    )
    return result


def policy_verifies(app: Any, parent_id: uuid.UUID) -> bool:
    result: bool = app.state.container.uow.run(
        lambda uow: audit(app).verify_policy_chain(uow, parent_id), write=False
    )
    return result


def tamper(db: sqlite3.Connection, table: str, statement: str, *params: Any) -> None:
    db.execute(f"DROP TRIGGER IF EXISTS {table}_no_update")
    db.execute(statement, params)


def system_household_entry(app: Any, parent_id: uuid.UUID) -> uuid.UUID:
    ctx = AuditContext.system(ORIGIN, RUN_AT)
    entry: uuid.UUID = write(
        app,
        lambda uow: audit(app).record_household_change(
            uow,
            ctx,
            parent_id=parent_id,
            action="CHILD_UPDATED",
            target_type="CHILD",
            target_id=uuid.uuid4(),
            previous_value=None,
            new_value=None,
        ),
    )
    return entry


# ----------------------------------------------------------------------------- household, v3
def test_new_household_entries_are_version_3_without_an_origin(
    business_app: Any, parent: Session, db: sqlite3.Connection
) -> None:
    rows = db.execute(
        "SELECT DISTINCT hash_version, origin, origin_run_at FROM household_audit_records"
        " WHERE parent_id = ?",
        (str(parent.user_id),),
    ).fetchall()
    assert [tuple(r) for r in rows] == [(3, None, None)]
    assert household_verifies(business_app, parent.user_id)


def test_a_system_entry_records_its_origin_and_verifies(
    business_app: Any, parent: Session, db: sqlite3.Connection
) -> None:
    entry = system_household_entry(business_app, parent.user_id)
    row = db.execute("SELECT * FROM household_audit_records WHERE id = ?", (str(entry),)).fetchone()
    assert (row["actor_type"], row["actor_user_id"], row["actor_device_id"]) == (
        "SYSTEM",
        None,
        None,
    )
    assert (row["source_ip_enc"], row["origin"], row["hash_version"]) == (None, ORIGIN, 3)
    assert row["origin_run_at"] == RUN_AT.strftime(ISO)
    assert household_verifies(business_app, parent.user_id)


@pytest.mark.parametrize(
    ("column", "value"),
    [("origin", "job:another_job"), ("origin_run_at", "2020-01-01T00:00:00.000000Z")],
)
def test_altering_the_origin_breaks_the_household_chain(
    business_app: Any, parent: Session, db: sqlite3.Connection, column: str, value: str
) -> None:
    entry = system_household_entry(business_app, parent.user_id)
    tamper(
        db,
        "household_audit_records",
        f"UPDATE household_audit_records SET {column} = ? WHERE id = ?",  # noqa: S608
        value,
        str(entry),
    )
    assert not household_verifies(business_app, parent.user_id)


def test_relabelling_a_version_3_entry_as_version_2_breaks_the_chain(
    business_app: Any, parent: Session, db: sqlite3.Connection
) -> None:
    tamper(
        db,
        "household_audit_records",
        "UPDATE household_audit_records SET hash_version = 2 WHERE parent_id = ? AND seq = 1",
        str(parent.user_id),
    )
    assert not household_verifies(business_app, parent.user_id)


def append_legacy(app: Any, db: sqlite3.Connection, parent_id: uuid.UUID, version: int) -> None:
    """A version-1 PARENT or version-2 DEVICE entry, as written before migration 0005."""
    seq, prev = db.execute(
        "SELECT seq, record_hash FROM household_audit_records WHERE parent_id = ?"
        " ORDER BY seq DESC LIMIT 1",
        (str(parent_id),),
    ).fetchone()
    device = version == 2
    record = HouseholdAuditRecord(
        id=uuid.uuid4(),
        parent_id=parent_id,
        seq=seq + 1,
        action="DEVICE_ENROLLED" if device else "PROFILE_UPDATED",
        target_type="DEVICE" if device else "PARENT_ACCOUNT",
        target_id=uuid.uuid4() if device else parent_id,
        actor_type="DEVICE" if device else "PARENT",
        actor_user_id=None if device else parent_id,
        actor_device_id=uuid.uuid4() if device else None,
        occurred_at=UtcInstant(dt.datetime(2026, 11, 29, 9, 0, tzinfo=dt.UTC)),
        source_ip=IP,
        previous_value=None,
        new_value=to_json_text({"display_name": "[changed]"}),
        prev_hash=prev,
        hash_version=version,
    )
    cipher = app.state.container.business.cipher
    db.execute(
        "INSERT INTO household_audit_records (id, parent_id, seq, action, target_type, target_id,"
        " actor_type, actor_user_id, actor_device_id, occurred_at, source_ip_enc, previous_value,"
        " new_value, prev_hash, record_hash, hash_version)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?)",
        (
            str(record.id),
            str(parent_id),
            record.seq,
            record.action,
            record.target_type,
            str(record.target_id),
            record.actor_type,
            None if record.actor_user_id is None else str(record.actor_user_id),
            None if record.actor_device_id is None else str(record.actor_device_id),
            record.occurred_at.value.strftime(ISO),
            cipher.encrypt(IP, aad=HOUSEHOLD_IP_AAD),
            record.new_value,
            record.prev_hash,
            record.computed_hash(),
            version,
        ),
    )


def test_version_1_and_2_entries_still_verify_in_a_chain_with_version_3(
    business_app: Any, parent: Session, db: sqlite3.Connection
) -> None:
    append_legacy(business_app, db, parent.user_id, 1)
    append_legacy(business_app, db, parent.user_id, 2)
    system_household_entry(business_app, parent.user_id)
    versions = [
        r[0]
        for r in db.execute(
            "SELECT hash_version FROM household_audit_records WHERE parent_id = ? ORDER BY seq",
            (str(parent.user_id),),
        )
    ]
    assert {1, 2, 3} <= set(versions)
    assert household_verifies(business_app, parent.user_id)


# ----------------------------------------------------------------------------- policy chain, v1
def test_the_policy_formula_covers_every_column_but_the_hashes() -> None:
    record = PolicyAuditRecord(
        id=uuid.uuid4(),
        parent_id=uuid.uuid4(),
        seq=1,
        child_id=uuid.uuid4(),
        policy_id=uuid.uuid4(),
        device_id=None,
        action="POLICY_CREATED",
        policy_version=1,
        actor_user_id=None,
        actor_role="SYSTEM",
        occurred_at=UtcInstant(RUN_AT),
        source_ip=None,
        previous_value=None,
        new_value="{}",
        prev_hash=GENESIS_HASH,
        origin=ORIGIN,
        origin_run_at=UtcInstant(RUN_AT),
        hash_version=1,
        created_at=UtcInstant(RUN_AT),
    )
    columns = {c.name for c in PolicyAuditRow.__table__.columns}
    expected = (columns - {"prev_hash", "record_hash", "source_ip_enc"}) | {"source_ip"}
    assert set(record.hash_fields()) == expected


def policy_entry(app: Any, parent_id: uuid.UUID, ctx: AuditContext) -> uuid.UUID:
    entry: uuid.UUID = write(
        app,
        lambda uow: audit(app).record_policy_change(
            uow,
            ctx,
            parent_id=parent_id,
            child_id=uuid.uuid4(),
            policy_id=uuid.uuid4(),
            device_id=None,
            action="POLICY_CREATED",
            policy_version=1,
            previous_value=None,
            new_value={"weekday_quota_min": 120},
        ),
    )
    return entry


@pytest.fixture
def policy_chain(business_app: Any, parent: Session) -> dict[str, uuid.UUID]:
    """One SYSTEM entry (a backfill) and one PARENT entry (a publish) in the household's chain."""
    return {
        "SYSTEM": policy_entry(business_app, parent.user_id, AuditContext.system(ORIGIN, RUN_AT)),
        "PARENT": policy_entry(
            business_app,
            parent.user_id,
            AuditContext(actor_user_id=parent.user_id, actor_role="PARENT", source_ip=IP),
        ),
    }


def test_policy_entries_record_their_origin_and_verify(
    business_app: Any,
    parent: Session,
    db: sqlite3.Connection,
    policy_chain: dict[str, uuid.UUID],
) -> None:
    rows = {
        r["actor_role"]: r
        for r in db.execute(
            "SELECT * FROM policy_audit_records WHERE parent_id = ? ORDER BY seq",
            (str(parent.user_id),),
        )
    }
    system, by_parent = rows["SYSTEM"], rows["PARENT"]
    assert (system["origin"], system["origin_run_at"]) == (ORIGIN, RUN_AT.strftime(ISO))
    assert (system["source_ip_enc"], system["actor_user_id"]) == (None, None)
    assert (by_parent["origin"], by_parent["origin_run_at"]) == (None, None)
    assert by_parent["source_ip_enc"] is not None
    assert {system["hash_version"], by_parent["hash_version"]} == {1}
    assert policy_verifies(business_app, parent.user_id)


@pytest.mark.parametrize(
    ("actor", "column", "value"),
    [
        ("PARENT", "actor_role", "ADMIN"),
        ("PARENT", "actor_user_id", "00000000-0000-4000-8000-0000000000aa"),
        ("SYSTEM", "origin", "job:another_job"),
        ("SYSTEM", "origin_run_at", "2020-01-01T00:00:00.000000Z"),
        ("PARENT", "created_at", "2020-01-01T00:00:00.000000Z"),
        ("PARENT", "new_value", '{"weekday_quota_min":600}'),
    ],
)
def test_altering_any_policy_column_breaks_the_chain(  # noqa: PLR0917 - parametrized
    business_app: Any,
    parent: Session,
    db: sqlite3.Connection,
    policy_chain: dict[str, uuid.UUID],
    actor: str,
    column: str,
    value: str,
) -> None:
    tamper(
        db,
        "policy_audit_records",
        f"UPDATE policy_audit_records SET {column} = ? WHERE id = ?",  # noqa: S608
        value,
        str(policy_chain[actor]),
    )
    assert not policy_verifies(business_app, parent.user_id)
