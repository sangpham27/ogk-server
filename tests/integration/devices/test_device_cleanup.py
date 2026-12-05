"""Credential and pairing-code retention (tasks T095, T289; FR-022, R-10; data-model.md §3.3).

``cleanup_auth`` also deletes device credentials and pairing codes:

- A credential row, revoked or not, is kept until ``expires_at + 24 h``. Until it expires a
  revoked device's credential answers 403 DEVICE_REVOKED (revocation list); this overrides
  T095's first rule of deleting revoked credentials 24 h after revocation.
- A pairing code is deleted 24 h after it expired or was used. The device keeps its copy of
  the consent.
"""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.platform.jobs import CancelToken
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    code_rows,
    credential_rows,
    device_rows,
    enroll_new,
    new_code,
    refresh,
    revoke,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-022")]


def cleanup(app: Any) -> int:
    deleted: int = app.state.container.business.devices.cleanup.run(CancelToken())
    return deleted


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


def kinds(db: sqlite3.Connection, device_id: str) -> list[str]:
    return sorted(r["kind"] for r in credential_rows(db, device_id))


def test_a_credential_is_kept_until_a_day_after_it_expires(
    business_app: Any, device: EnrolledDevice, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    fake_clock.advance(days=1, minutes=15)  # the access token expired exactly 24 h ago: kept
    cleanup(business_app)
    assert kinds(db, device.device_id) == ["ACCESS", "REFRESH"]

    fake_clock.advance(seconds=1)
    cleanup(business_app)
    assert kinds(db, device.device_id) == ["REFRESH"]

    fake_clock.advance(days=90)
    cleanup(business_app)
    assert kinds(db, device.device_id) == []


def test_a_revoked_credential_stays_on_the_revocation_list_until_then(
    business_app: Any,
    *,
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    contract: Any,
) -> None:
    assert revoke(bclient, home, device.device_id).status_code == 200
    fake_clock.advance(days=2)
    cleanup(business_app)

    assert kinds(db, device.device_id) == ["REFRESH"]  # the revoked refresh token is kept
    contract.assert_error(refresh(bclient, device), 403, "DEVICE_REVOKED")


def test_a_pairing_code_is_deleted_a_day_after_it_expired_or_was_used(
    business_app: Any,
    *,
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    new_code(bclient, home)  # an unused code, issued at the same time as the used one
    assert len(code_rows(db)) == 2

    fake_clock.advance(days=1, seconds=1)  # used over 24 h ago; unused expired 23 h 50 min ago
    cleanup(business_app)
    assert [r["consumed_at"] is None for r in code_rows(db)] == [True]

    fake_clock.advance(minutes=10)
    cleanup(business_app)
    assert code_rows(db) == []
    (row,) = device_rows(db)  # the device keeps its copy of the consent
    assert (row["consent_text_version"], row["status"]) == ("v1", "ACTIVE")


def test_the_job_stops_at_a_safe_point_when_cancelled(
    business_app: Any, device: EnrolledDevice, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    fake_clock.advance(days=100)
    token = CancelToken()
    token.cancel()
    assert business_app.state.container.business.devices.cleanup.run(token) == 0
    assert kinds(db, device.device_id) == ["ACCESS", "REFRESH"]
