"""Device audit (tasks T287, T306; FR-022a, FR-073a, R-14, R-39; US2.21 - US2.23).

- Every pairing-code issue, enrollment, rename, revocation and removal writes one household audit
  entry with its actor, source address and changed fields. Enrollment is done by the *device*
  (``actor_type = 'DEVICE'``, its id, the enrolling request's address); the reuse revocation also
  by the device, with origin ``refresh-reuse`` (constitution 1.1.0, R-39; it was ``SYSTEM``
  before); the others by the parent.
- Status changes keep old and new values; device names appear only as ``"[changed]"``.
- Every new entry uses hash version 3 (from migration 0005), and a household chain mixing US1,
  parent and device entries verifies.
- The raw database and its WAL never contain a pairing code, fingerprint, or token.

The 503 CLIENT_ADDRESS_UNAVAILABLE cases are in the route tests: code request
(test_codes_and_consent), enrollment (test_enrollment), rename, revoke and remove
(test_device_management).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import NEW_PASSWORD, PASSWORD, change_password
from tests.api.devices.conftest import (
    FINGERPRINT,
    EnrolledDevice,
    Household,
    enroll,
    new_code,
    refresh,
    remove,
    rename,
    revoke,
    rotated,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-022a", "FR-073a")]


def entries(db: sqlite3.Connection, parent_id: uuid.UUID) -> list[sqlite3.Row]:
    """The household's device entries (activating the account already wrote a US1 entry)."""
    db.row_factory = sqlite3.Row
    return db.execute(
        "SELECT * FROM household_audit_records WHERE parent_id = ? AND target_type IN"
        " ('DEVICE', 'ENROLLMENT_CODE') ORDER BY seq",
        (str(parent_id),),
    ).fetchall()


def decoded(app: Any, parent_id: uuid.UUID) -> list[Any]:
    """The household's records as the audit store reads them (source addresses decrypted)."""
    from ogk.modules.audit.infrastructure.store import SqlAuditStore  # noqa: PLC0415

    container = app.state.container
    business = container.business
    records: list[Any] = container.uow.run(
        lambda uow: SqlAuditStore(uow.session, business.cipher).household_records(parent_id),
        write=False,
    )
    return records


def enroll_device(client: TestClient, home: Household) -> tuple[str, EnrolledDevice]:
    code = new_code(client, home)
    response = enroll(client, code)
    assert response.status_code == 201, response.text
    body = response.json()
    return code, EnrolledDevice(body["device_id"], body["access_token"], body["refresh_token"])


def test_enrollment_is_recorded_with_the_device_as_actor(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    _, device = enroll_device(bclient, home)

    issued, enrolled = entries(db, home.session.user_id)
    assert issued["action"] == "ENROLLMENT_CODE_ISSUED"
    assert enrolled["action"] == "DEVICE_ENROLLED"
    assert (enrolled["target_type"], enrolled["target_id"]) == ("DEVICE", device.device_id)
    assert enrolled["actor_type"] == "DEVICE"
    assert enrolled["actor_device_id"] == device.device_id
    assert enrolled["actor_user_id"] is None
    assert enrolled["hash_version"] == 3
    assert enrolled["previous_value"] is None
    assert json.loads(enrolled["new_value"]) == {
        "status": "ACTIVE",
        "name": "[changed]",
        "consent_text_version": "v1",
    }
    # The enrolling request's address, encrypted like every other entry's.
    records = {r.action: r for r in decoded(business_app, home.session.user_id)}
    assert records["DEVICE_ENROLLED"].source_ip is not None
    assert records["DEVICE_ENROLLED"].actor_device_id == uuid.UUID(device.device_id)
    # The same test client made both requests.
    assert records["DEVICE_ENROLLED"].source_ip == records["ENROLLMENT_CODE_ISSUED"].source_ip


def test_every_device_change_is_one_entry_with_its_actor(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    _, first = enroll_device(bclient, home)
    assert rename(bclient, home, first.device_id, "Renamed PC", 1).status_code == 200
    assert revoke(bclient, home, first.device_id).status_code == 200
    assert remove(bclient, home, first.device_id).status_code == 204
    _, second = enroll_device(bclient, home)
    rotated(second, refresh(bclient, second))
    assert refresh(bclient, second).status_code == 401  # reuse: the device is revoked

    rows = entries(db, home.session.user_id)
    summary = [
        (r["action"], r["actor_type"], r["source_ip_enc"] is not None, r["hash_version"])
        for r in rows
    ]
    assert summary == [
        ("ENROLLMENT_CODE_ISSUED", "PARENT", True, 3),
        ("DEVICE_ENROLLED", "DEVICE", True, 3),
        ("DEVICE_RENAMED", "PARENT", True, 3),
        ("DEVICE_REVOKED", "PARENT", True, 3),
        ("DEVICE_REMOVED", "PARENT", True, 3),
        ("ENROLLMENT_CODE_ISSUED", "PARENT", True, 3),
        ("DEVICE_ENROLLED", "DEVICE", True, 3),
        ("DEVICE_REVOKED", "DEVICE", True, 3),
    ]
    assert [r["origin"] for r in rows] == [None] * 7 + ["refresh-reuse"]
    assert rows[-1]["actor_device_id"] == second.device_id
    values = {r["action"]: (r["previous_value"], r["new_value"]) for r in rows[:5]}
    assert [json.loads(v) for v in values["DEVICE_REVOKED"]] == [
        {"status": "ACTIVE"},
        {"status": "REVOKED"},
    ]
    assert [json.loads(v) for v in values["DEVICE_REMOVED"]] == [
        {"status": "REVOKED"},
        {"status": "REMOVED", "consent": "WITHDRAWN"},
    ]
    stored = json.dumps([dict(r) for r in rows], default=str)
    for name in ("Study PC", "Renamed PC"):
        assert name not in stored  # names only as "[changed]"


def test_a_chain_mixing_us1_parent_and_device_entries_verifies(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    assert change_password(bclient, home.session, PASSWORD, NEW_PASSWORD).status_code == 204
    _, device = enroll_device(bclient, home)
    rotated(device, refresh(bclient, device))
    assert refresh(bclient, device).status_code == 401

    db.row_factory = sqlite3.Row
    rows = db.execute(
        "SELECT action, actor_type FROM household_audit_records WHERE parent_id = ?",
        (str(home.session.user_id),),
    ).fetchall()
    assert {r["actor_type"] for r in rows} == {"PARENT", "DEVICE"}  # no SYSTEM (R-39)
    assert "PASSWORD_CHANGED" in {r["action"] for r in rows}
    container = business_app.state.container
    assert container.uow.run(
        lambda uow: container.business.audit.verify_household_chain(uow, home.session.user_id),
        write=False,
    )


def test_the_raw_database_and_wal_hold_no_code_fingerprint_or_token(
    business_app: Any, bclient: TestClient, home: Household, migrated_db: Path
) -> None:
    """Read while the application still holds the database open, so the WAL is not yet folded
    into the main file. The shared-memory index (-shm) holds no row data and is locked by SQLite,
    so it is not read."""
    code, device = enroll_device(bclient, home)
    second = rotated(device, refresh(bclient, device))
    secrets = [
        code,
        code.replace("-", ""),
        FINGERPRINT,
        device.access_token,
        device.refresh_token,
        second.access_token,
        second.refresh_token,
    ]
    wal = migrated_db.with_name(migrated_db.name + "-wal")
    live = migrated_db.read_bytes() + (wal.read_bytes() if wal.exists() else b"")
    assert wal.exists()  # the check really covers the WAL
    assert wal.stat().st_size > 0
    for secret in secrets:
        assert secret.encode() not in live

    business_app.state.container.engine.dispose()  # last connection: checkpoint into the file
    for secret in secrets:
        assert secret.encode() not in migrated_db.read_bytes()
