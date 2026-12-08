"""Durable refresh retries (tasks T084; research R-10; agent-sync-protocol §4).

The agent sends every refresh with an ``Idempotency-Key``. When the response is lost it retries
with the same old token and the same key. The server stored the key on the rotated row, so within
60 s, while the successor refresh token is unused, the retry revokes the unused successor pair and
issues a fresh one, even after the application was re-created. Anything else is reuse.
"""

from __future__ import annotations

import contextlib
import sqlite3
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    credential_rows,
    device_status,
    enroll_new,
    refresh,
    rotated,
)

pytestmark = [pytest.mark.security, pytest.mark.req("FR-020")]


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


@pytest.fixture
def key() -> str:
    return str(uuid.uuid4())


def revoked_ids(db: sqlite3.Connection, device_id: str) -> set[str]:
    return {r["id"] for r in credential_rows(db, device_id) if r["revoked_at"] is not None}


def test_a_retry_with_the_same_key_gets_a_fresh_pair_and_revokes_the_lost_one(
    business_app: Any,
    *,
    bclient: TestClient,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    key: str,
    contract: Any,
) -> None:
    before = {r["id"] for r in credential_rows(db, device.device_id)}
    lost = rotated(device, refresh(bclient, device, key=key))  # the agent never saw this pair
    lost_rows = {r["id"] for r in credential_rows(db, device.device_id)} - before
    fake_clock.advance(seconds=59)

    retry = refresh(bclient, device, key=key)

    contract.assert_matches(retry, "TokenPair", status=200)
    fresh = rotated(device, retry)
    assert fresh.refresh_token not in (lost.refresh_token, device.refresh_token)
    assert fresh.access_token != lost.access_token
    # Exactly the lost pair is revoked: its refresh token and the access token issued with it.
    revoked = revoked_ids(db, device.device_id)
    rows = {r["id"]: r for r in credential_rows(db, device.device_id)}
    assert {rows[i]["kind"] for i in revoked} == {"ACCESS", "REFRESH"}
    assert len(revoked) == 2
    assert revoked <= lost_rows
    assert device_status(db, device.device_id) == "ACTIVE"
    # The fresh pair works; the original access token was never revoked.
    authenticate = business_app.state.container.business.devices.authenticate.execute
    assert str(authenticate(fresh.access_token).device_id) == device.device_id
    assert str(authenticate(device.access_token).device_id) == device.device_id
    assert refresh(bclient, fresh).status_code == 200


def test_the_retry_works_after_the_application_is_re_created(
    settings: Settings,
    *,
    bclient: TestClient,
    device: EnrolledDevice,
    fake_clock: FakeClock,
    fast_hasher: Any,
    key: str,
) -> None:
    rotated(device, refresh(bclient, device, key=key))
    fake_clock.advance(seconds=30)

    with _fresh_client(settings, fake_clock, fast_hasher) as restarted:
        fresh = rotated(device, refresh(restarted, device, key=key))
        assert refresh(restarted, fresh).status_code == 200


def test_a_second_retry_within_the_window_also_succeeds(
    bclient: TestClient, device: EnrolledDevice, fake_clock: FakeClock, key: str
) -> None:
    rotated(device, refresh(bclient, device, key=key))
    fake_clock.advance(seconds=20)
    rotated(device, refresh(bclient, device, key=key))
    fake_clock.advance(seconds=20)
    latest = rotated(device, refresh(bclient, device, key=key))
    assert refresh(bclient, latest).status_code == 200


@pytest.mark.parametrize(
    "case", ["after_60_s", "different_key", "no_key", "successor_used"], ids=str
)
def test_any_other_repeat_is_reuse(
    bclient: TestClient,
    *,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    key: str,
    contract: Any,
    case: str,
) -> None:
    first_key = None if case == "no_key" else key
    successor = rotated(device, refresh(bclient, device, key=first_key))
    retry_key = first_key
    if case == "after_60_s":
        fake_clock.advance(seconds=60)
    elif case == "different_key":
        retry_key = str(uuid.uuid4())
    elif case == "successor_used":
        rotated(successor, refresh(bclient, successor))

    contract.assert_error(refresh(bclient, device, key=retry_key), 401, "REFRESH_REUSED")

    assert device_status(db, device.device_id) == "REVOKED"
    assert all(r["revoked_at"] is not None for r in credential_rows(db, device.device_id))


@contextlib.contextmanager
def _fresh_client(settings: Settings, clock: FakeClock, hasher: Any) -> Iterator[TestClient]:
    """A new container and application on the same database and clock (a server restart)."""
    from ogk.bootstrap import build_container  # noqa: PLC0415
    from ogk.main import create_app  # noqa: PLC0415

    app = create_app(
        settings, build_container(settings, clock=clock, hasher=hasher), start_jobs=False
    )
    try:
        with TestClient(app, base_url="https://testserver") as client:
            yield client
    finally:
        app.state.container.engine.dispose()
