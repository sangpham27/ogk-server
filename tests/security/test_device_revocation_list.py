"""Credentials and the revocation list (tasks T286; FR-020, FR-022; US2.11, US2.12, US2.27).

- Refresh reuse marks the device REVOKED with a ``SYSTEM`` household audit record that has no
  source address (no request of the household triggered it).
- A wrong fingerprint is 401 REFRESH_INVALID with a ``DEVICE_REFRESH_INVALID`` event; the device
  and its current token are untouched.
- Revoked credential rows are kept as hashes. Lookup order (R-10): no row 401; expired row 401,
  even if revoked; revoked row or a device that is not ACTIVE 403 DEVICE_REVOKED. So an agent that
  was offline when its device was revoked still learns it days later, until its token would have
  expired.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.shared.domain.errors import PermissionDenied, Unauthenticated
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    credential_rows,
    device_status,
    enroll_new,
    refresh,
    rotated,
    security_events,
)

pytestmark = [pytest.mark.security, pytest.mark.req("FR-020", "FR-022")]


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


def authenticate(app: Any, token: str) -> Any:
    return app.state.container.business.devices.authenticate.execute(token)


def household_entries(db: sqlite3.Connection, action: str) -> list[sqlite3.Row]:
    db.row_factory = sqlite3.Row
    return db.execute(
        "SELECT * FROM household_audit_records WHERE action = ? ORDER BY seq", (action,)
    ).fetchall()


def verifies(app: Any, parent_id: Any) -> bool:
    container = app.state.container
    result: bool = container.uow.run(
        lambda uow: container.business.audit.verify_household_chain(uow, parent_id), write=False
    )
    return result


def test_reuse_revokes_the_device_with_a_system_audit_record(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
) -> None:
    rotated(device, refresh(bclient, device))
    assert refresh(bclient, device).status_code == 401

    (entry,) = household_entries(db, "DEVICE_REVOKED")
    assert entry["parent_id"] == str(home.session.user_id)
    assert entry["target_type"] == "DEVICE"
    assert entry["target_id"] == device.device_id
    assert entry["actor_type"] == "SYSTEM"
    assert entry["actor_user_id"] is None
    assert entry["actor_device_id"] is None
    assert entry["source_ip_enc"] is None
    assert entry["hash_version"] == 2
    assert json.loads(entry["previous_value"]) == {"status": "ACTIVE"}
    assert json.loads(entry["new_value"]) == {"status": "REVOKED"}
    assert verifies(business_app, home.session.user_id)
    (event,) = security_events(db, "DEVICE_REFRESH_REUSE")
    assert event["user_id"] == str(home.session.user_id)
    assert event["source_ip_enc"] is not None  # the request that presented the used token


def test_a_wrong_fingerprint_records_an_event_and_revokes_nothing(
    bclient: TestClient, home: Household, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    assert refresh(bclient, device, fingerprint="fp-another-computer-xyz").status_code == 401

    (event,) = security_events(db, "DEVICE_REFRESH_INVALID")
    assert event["device_id"] == device.device_id
    assert event["user_id"] == str(home.session.user_id)
    assert event["reason_code"] == "FINGERPRINT_MISMATCH"
    assert household_entries(db, "DEVICE_REVOKED") == []
    assert all(r["revoked_at"] is None for r in credential_rows(db, device.device_id))
    assert refresh(bclient, device).status_code == 200


def revoke_by_reuse(client: TestClient, device: EnrolledDevice) -> EnrolledDevice:
    current = rotated(device, refresh(client, device))
    assert refresh(client, device).status_code == 401
    return current


def remove_directly(db: sqlite3.Connection, device: EnrolledDevice) -> EnrolledDevice:
    """Removal lands with T094; until then the state it leaves is written directly."""
    db.execute(
        "UPDATE devices SET status = 'REMOVED', removed_at = '2026-11-29T08:00:00.000000Z'"
        " WHERE id = ?",
        (device.device_id,),
    )
    db.execute(
        "UPDATE device_credentials SET revoked_at = '2026-11-29T08:00:00.000000Z'"
        " WHERE device_id = ?",
        (device.device_id,),
    )
    return device


@pytest.mark.parametrize("how", ["revoked", "removed"])
def test_an_old_refresh_token_learns_of_the_revocation_until_it_would_have_expired(
    bclient: TestClient,
    *,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    contract: Any,
    how: str,
) -> None:
    current = revoke_by_reuse(bclient, device) if how == "revoked" else remove_directly(db, device)
    issued = fake_clock.now()

    fake_clock.advance(days=2)  # the agent was offline
    contract.assert_error(refresh(bclient, current), 403, "DEVICE_REVOKED")
    fake_clock.set(issued + dt.timedelta(days=90, seconds=-1))
    contract.assert_error(refresh(bclient, current), 403, "DEVICE_REVOKED")
    fake_clock.set(issued + dt.timedelta(days=90))
    contract.assert_error(refresh(bclient, current), 401, "REFRESH_INVALID")


@pytest.mark.parametrize("how", ["revoked", "removed"])
def test_an_old_access_token_learns_of_the_revocation_until_it_expires(
    business_app: Any,
    *,
    bclient: TestClient,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    how: str,
) -> None:
    current = revoke_by_reuse(bclient, device) if how == "revoked" else remove_directly(db, device)
    issued = fake_clock.now()

    fake_clock.set(issued + dt.timedelta(minutes=14, seconds=59))
    with pytest.raises(PermissionDenied) as revoked:
        authenticate(business_app, current.access_token)
    assert revoked.value.code == "DEVICE_REVOKED"
    fake_clock.set(issued + dt.timedelta(minutes=15))
    with pytest.raises(Unauthenticated) as expired:
        authenticate(business_app, current.access_token)
    assert expired.value.code == "TOKEN_EXPIRED"


def test_revocation_is_final(
    bclient: TestClient, device: EnrolledDevice, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    current = revoke_by_reuse(bclient, device)
    fake_clock.advance(minutes=30)
    assert refresh(bclient, current).status_code == 403
    assert device_status(db, device.device_id) == "REVOKED"
