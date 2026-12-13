"""Device tokens (tasks T083; FR-020 - FR-022, research R-10; US2.11, US2.24).

- An access token lives 15 minutes; a refresh token 90 days from issue, and every refresh issues
  a new one with a fresh 90 days (no absolute cap).
- Every refresh rotates the refresh token. Presenting a used one again (outside the grace re-issue
  of T084) is reuse: 401 REFRESH_REUSED, every credential revoked, the device REVOKED, and a
  ``DEVICE_REFRESH_REUSE`` security event.
- The request is bound to ``device_id`` and the fingerprint. A mismatch is 401 REFRESH_INVALID
  with a ``DEVICE_REFRESH_INVALID`` event, and the current token keeps working.
- At most 30 refreshes per 10 minutes per device (429 RATE_LIMITED with Retry-After).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import sqlite3
import uuid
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

pytestmark = [
    pytest.mark.security,
    pytest.mark.req("FR-020", "FR-021", "FR-022", "FR-076", "FR-124"),
]
ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


def stamp(value: dt.datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def authenticate(app: Any, token: str) -> Any:
    return app.state.container.business.devices.authenticate.execute(token)


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


# --------------------------------------------------------------------- lifetimes
def test_an_access_token_lives_fifteen_minutes(
    business_app: Any, device: EnrolledDevice, fake_clock: FakeClock
) -> None:
    fake_clock.advance(minutes=14, seconds=59)
    assert str(authenticate(business_app, device.access_token).device_id) == device.device_id
    fake_clock.advance(seconds=1)
    with pytest.raises(Unauthenticated) as expired:
        authenticate(business_app, device.access_token)
    assert expired.value.code == "TOKEN_EXPIRED"


def test_a_refresh_returns_a_token_pair_with_fresh_lifetimes(
    bclient: TestClient, device: EnrolledDevice, fake_clock: FakeClock, contract: Any
) -> None:
    fake_clock.advance(days=3)
    now = fake_clock.now()
    body = contract.assert_matches(refresh(bclient, device), "TokenPair", status=200)
    assert set(body) == {
        "access_token",
        "access_expires_at",
        "refresh_token",
        "refresh_expires_at",
        "server_time",
    }
    assert body["server_time"] == stamp(now)
    assert body["access_expires_at"] == stamp(now + dt.timedelta(minutes=15))
    assert body["refresh_expires_at"] == stamp(now + dt.timedelta(days=90))


def test_a_refresh_token_expires_ninety_days_after_issue(
    bclient: TestClient, device: EnrolledDevice, fake_clock: FakeClock, contract: Any
) -> None:
    fake_clock.advance(days=90)
    contract.assert_error(refresh(bclient, device), 401, "REFRESH_INVALID")


def test_each_refresh_gives_a_fresh_ninety_days_without_a_cap(
    business_app: Any, bclient: TestClient, device: EnrolledDevice, fake_clock: FakeClock
) -> None:
    current = device
    for _ in range(3):  # 267 days after enrollment, far past the first token's 90 days
        fake_clock.advance(days=89)
        current = rotated(current, refresh(bclient, current))
    assert str(authenticate(business_app, current.access_token).device_id) == device.device_id


# --------------------------------------------------------------------- rotation
def test_a_refresh_rotates_the_refresh_token(
    business_app: Any,
    bclient: TestClient,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    key = str(uuid.uuid4())
    fake_clock.advance(minutes=13)
    new = rotated(device, refresh(bclient, device, key=key))

    assert new.refresh_token != device.refresh_token
    assert new.access_token != device.access_token
    assert str(authenticate(business_app, new.access_token).device_id) == device.device_id
    rows = credential_rows(db, device.device_id)
    old = next(r for r in rows if r["kind"] == "REFRESH" and r["used_at"] is not None)
    successor = next(r for r in rows if r["id"] == old["replaced_by_id"])
    assert successor["kind"] == "REFRESH"
    assert successor["used_at"] is None
    assert successor["family_id"] == old["family_id"]
    assert old["rotation_key"] == key
    assert old["used_at"] == fake_clock.now().strftime(ISO)
    assert old["revoked_at"] is None
    assert len(rows) == 4  # two pairs, each stored as SHA-256 hashes only
    assert successor["token_hash"] == hashlib.sha256(new.refresh_token.encode()).digest()


def test_the_new_refresh_token_refreshes_again(bclient: TestClient, device: EnrolledDevice) -> None:
    second = rotated(device, refresh(bclient, device))
    third = rotated(second, refresh(bclient, second))
    assert len({device.refresh_token, second.refresh_token, third.refresh_token}) == 3


# --------------------------------------------------------------------- reuse
def test_reusing_a_refresh_token_revokes_the_device(
    business_app: Any,
    bclient: TestClient,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    new = rotated(device, refresh(bclient, device))

    contract.assert_error(refresh(bclient, device), 401, "REFRESH_REUSED")

    assert device_status(db, device.device_id) == "REVOKED"
    assert all(r["revoked_at"] is not None for r in credential_rows(db, device.device_id))
    events = security_events(db, "DEVICE_REFRESH_REUSE")
    assert [e["device_id"] for e in events] == [device.device_id]
    # Every credential of the device now answers "revoked": the agent learns it and wipes.
    contract.assert_error(refresh(bclient, new), 403, "DEVICE_REVOKED")
    with pytest.raises(PermissionDenied) as revoked:
        authenticate(business_app, new.access_token)
    assert revoked.value.code == "DEVICE_REVOKED"


def test_reuse_touches_no_other_device(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
) -> None:
    other = enroll_new(bclient, home, fingerprint="fp-other-computer-0001")
    rotated(device, refresh(bclient, device))
    assert refresh(bclient, device).status_code == 401
    assert device_status(db, other.device_id) == "ACTIVE"
    assert refresh(bclient, other, fingerprint="fp-other-computer-0001").status_code == 200


# --------------------------------------------------------------------- binding
def test_a_wrong_fingerprint_is_refused_and_keeps_the_chain(
    bclient: TestClient, device: EnrolledDevice, db: sqlite3.Connection, contract: Any
) -> None:
    contract.assert_error(
        refresh(bclient, device, fingerprint="fp-another-computer-xyz"), 401, "REFRESH_INVALID"
    )

    assert [e["device_id"] for e in security_events(db, "DEVICE_REFRESH_INVALID")] == [
        device.device_id
    ]
    assert device_status(db, device.device_id) == "ACTIVE"
    assert all(r["used_at"] is None for r in credential_rows(db, device.device_id))
    assert refresh(bclient, device).status_code == 200  # the presented token still works


def test_a_token_presented_for_another_device_is_refused(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    other = enroll_new(bclient, home, fingerprint="fp-other-computer-0001")
    contract.assert_error(
        refresh(bclient, device, device_id=other.device_id), 401, "REFRESH_INVALID"
    )
    assert device_status(db, device.device_id) == "ACTIVE"
    assert device_status(db, other.device_id) == "ACTIVE"
    assert refresh(bclient, device).status_code == 200


@pytest.mark.parametrize("which", ["unknown", "access"])
def test_anything_but_a_refresh_token_is_refused(
    bclient: TestClient, device: EnrolledDevice, contract: Any, which: str
) -> None:
    token = "x" * 43 if which == "unknown" else device.access_token
    contract.assert_error(refresh(bclient, device, token=token), 401, "REFRESH_INVALID")


def test_the_request_body_is_validated(bclient: TestClient, device: EnrolledDevice) -> None:
    assert refresh(bclient, device, fingerprint="short").status_code == 422
    assert refresh(bclient, device, device_id="not-a-uuid").status_code == 422
    assert refresh(bclient, device, key="not-a-uuid").status_code == 422


def test_a_deletion_pending_device_may_still_refresh(
    bclient: TestClient, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    """Its child is being deleted; it must still fetch the deletion instructions (FR-079a)."""
    db.execute("UPDATE devices SET status = 'DELETION_PENDING' WHERE id = ?", (device.device_id,))
    assert refresh(bclient, device).status_code == 200


# --------------------------------------------------------------------- rate limit
def test_refresh_is_limited_to_thirty_per_ten_minutes_per_device(
    bclient: TestClient,
    *,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    contract: Any,
) -> None:
    other = enroll_new(bclient, home, fingerprint="fp-other-computer-0001")
    current = device
    for _ in range(30):
        current = rotated(current, refresh(bclient, current))
        fake_clock.advance(seconds=10)

    limited = refresh(bclient, current)
    contract.assert_error(limited, 429, "RATE_LIMITED")
    assert int(limited.headers["Retry-After"]) > 0
    assert [e["device_id"] for e in security_events(db, "RATE_LIMITED")] == [device.device_id]
    # Another device of the same household is not affected.
    assert refresh(bclient, other, fingerprint="fp-other-computer-0001").status_code == 200
    # The limited request changed nothing: after the window the same token still refreshes.
    fake_clock.advance(minutes=10)
    assert refresh(bclient, current).status_code == 200
