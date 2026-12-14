"""A parent's revoke and removal are security events (tasks T394, T395; US7.7; FR-124; research
R-83; data-model.md ``security_events``).

Each writes exactly one event, in the same transaction as the status change and its household
record: type ``DEVICE_REVOKED`` or ``DEVICE_REMOVED``, ``user_id`` the parent, ``device_id``,
the request's address (encrypted) and reason code ``PARENT``. A revoke that rolls back writes
none. The refresh-reuse revocation keeps its single ``DEVICE_REFRESH_REUSE`` event, and neither
change writes a policy audit record.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.audit.infrastructure.store import SECURITY_IP_AAD
from tests.api.devices.conftest import (
    Household,
    device_status,
    enroll_new,
    refresh,
    remove,
    revoke,
    rotated,
    security_events,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-124", "FR-076")]

ADDRESS = "testclient"


def fingerprint() -> str:
    return f"fp-{uuid.uuid4().hex}"


def decrypted_ip(app: Any, row: sqlite3.Row) -> str:
    cipher = app.state.container.business.cipher
    value: str = cipher.decrypt_str(row["source_ip_enc"], aad=SECURITY_IP_AAD)
    return value


def policy_audit_count(db: sqlite3.Connection) -> int:
    return int(db.execute("SELECT count(*) FROM policy_audit_records").fetchone()[0])


def test_a_revoke_writes_one_device_revoked_event(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device = enroll_new(bclient, home, fingerprint=fingerprint())
    assert revoke(bclient, home, device.device_id).status_code == 200

    (event,) = security_events(db, "DEVICE_REVOKED")
    assert str(uuid.UUID(event["user_id"])) == str(home.session.user_id)
    assert str(uuid.UUID(event["device_id"])) == device.device_id
    assert decrypted_ip(business_app, event) == ADDRESS
    assert event["reason_code"] == "PARENT"


def test_a_removal_writes_one_device_removed_event(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device = enroll_new(bclient, home, fingerprint=fingerprint())
    assert remove(bclient, home, device.device_id).status_code == 204

    (event,) = security_events(db, "DEVICE_REMOVED")
    assert str(uuid.UUID(event["user_id"])) == str(home.session.user_id)
    assert str(uuid.UUID(event["device_id"])) == device.device_id
    assert decrypted_ip(business_app, event) == ADDRESS
    assert event["reason_code"] == "PARENT"
    assert security_events(db, "DEVICE_REVOKED") == []  # a removal is not also a revoke


# ----------------------------------------------------------------------------- regression
def test_a_revoke_that_rolls_back_writes_no_event(
    business_app: Any,
    home: Household,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with TestClient(
        business_app, base_url="https://testserver", raise_server_exceptions=False
    ) as raw:
        device = enroll_new(raw, home, fingerprint=fingerprint())
        audit = business_app.state.container.business.devices.ctx.audit

        def fail(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("the household audit write failed")

        monkeypatch.setattr(audit, "record_household_change", fail)
        assert revoke(raw, home, device.device_id).status_code == 500
        monkeypatch.undo()
    assert device_status(db, device.device_id) == "ACTIVE"
    assert security_events(db, "DEVICE_REVOKED") == []


def test_a_refresh_reuse_keeps_its_single_event(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    fp = fingerprint()
    device = enroll_new(bclient, home, fingerprint=fp)
    rotated(device, refresh(bclient, device, fingerprint=fp))
    reused = refresh(bclient, device, fingerprint=fp)  # the rotated-out token: a reuse
    assert reused.status_code == 401, reused.text

    assert device_status(db, device.device_id) == "REVOKED"
    assert len(security_events(db, "DEVICE_REFRESH_REUSE")) == 1
    assert security_events(db, "DEVICE_REVOKED") == []


def test_revoke_and_removal_write_no_policy_audit_record(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    first = enroll_new(bclient, home, fingerprint=fingerprint())
    second = enroll_new(bclient, home, fingerprint=fingerprint())
    before = policy_audit_count(db)
    assert revoke(bclient, home, first.device_id).status_code == 200
    assert remove(bclient, home, second.device_id).status_code == 204
    assert policy_audit_count(db) == before
