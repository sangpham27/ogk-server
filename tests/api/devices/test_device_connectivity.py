"""``Device.connectivity``: latest revision and today's usage per device (task T316; US3.17;
FR-093; R-45; data-model.md ``device_daily_usage`` read model).

- ``latest_effective_revision``: the device's effective revision (1 before any change; raised by
  a publish).
- ``used_today_sec``: the device's ``device_daily_usage`` row for the child's current local date,
  or ``null`` without one.
- ``remaining_today_sec``: the governing version's quota for that day (weekday or weekend, in the
  child's time zone) in seconds, minus the used seconds, floored at 0. An override governs its
  device only.
- Two devices of one child have independent values; the list route carries them too.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.api.devices.conftest import EnrolledDevice, Household, enroll_new, get_device
from tests.api.policies.conftest import bearer, content, publish, publish_override

pytestmark = [pytest.mark.api, pytest.mark.req("FR-093")]

BERLIN = ZoneInfo("Europe/Berlin")
LATE_SUNDAY = dt.datetime(2026, 11, 29, 22, 50, tzinfo=dt.UTC)  # 23:50 Sunday in Berlin


def enrolled(client: TestClient, household: Household) -> EnrolledDevice:
    return enroll_new(client, household, fingerprint=f"fp-{uuid.uuid4().hex}")


def beat(client: TestClient, device: EnrolledDevice, clock: FakeClock, used: int) -> None:
    local = clock.now().astimezone(BERLIN).date().isoformat()
    response = client.post(
        f"{API}/device/heartbeats",
        json={
            "applied_effective_revision": 1,
            "state": "ACTIVE",
            "agent_version": "1.0.0-sim",
            "usage": {"local_date": local, "used_sec": used},
        },
        headers=bearer(device.access_token),
    )
    assert response.status_code == 200, response.text


def connectivity(client: TestClient, household: Household, device: EnrolledDevice) -> Any:
    response = get_device(client, household, device.device_id)
    assert response.status_code == 200, response.text
    return response.json()["connectivity"]


def test_a_new_device_has_revision_1_and_no_usage_yet(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    device = enrolled(bclient, home)
    body = contract.assert_matches(get_device(bclient, home, device.device_id), "Device", 200)
    seen = body["connectivity"]
    assert seen["latest_effective_revision"] == 1
    assert seen["used_today_sec"] is None
    assert seen["remaining_today_sec"] == 180 * 60  # Sunday: the default weekend quota


def test_used_and_remaining_follow_the_heartbeat_and_the_days_quota(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    beat(bclient, device, fake_clock, 600)
    seen = connectivity(bclient, home, device)
    assert (seen["used_today_sec"], seen["remaining_today_sec"]) == (600, 180 * 60 - 600)

    assert publish(bclient, home, 1, content(weekend_quota_min=10)).status_code == 201
    beat(bclient, device, fake_clock, 900)
    seen = connectivity(bclient, home, device)
    assert seen["latest_effective_revision"] == 2
    assert (seen["used_today_sec"], seen["remaining_today_sec"]) == (900, 0)  # floored at 0


@pytest.fixture
def late_sunday(fake_clock: FakeClock) -> FakeClock:
    """Set before the household exists: 23:50 on Sunday in Berlin."""
    fake_clock.set(LATE_SUNDAY)
    return fake_clock


def test_a_new_local_day_starts_without_usage_and_with_the_weekday_quota(
    late_sunday: FakeClock, bclient: TestClient, home: Household
) -> None:
    device = enrolled(bclient, home)
    beat(bclient, device, late_sunday, 1200)
    seen = connectivity(bclient, home, device)
    assert (seen["used_today_sec"], seen["remaining_today_sec"]) == (1200, 180 * 60 - 1200)

    late_sunday.advance(minutes=20)  # 00:10 on Monday in Berlin, 23:10 UTC still Sunday
    seen = connectivity(bclient, home, device)
    assert (seen["used_today_sec"], seen["remaining_today_sec"]) == (None, 120 * 60)


def test_two_devices_are_independent_and_an_override_governs_its_device_only(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    first, second = enrolled(bclient, home), enrolled(bclient, home)
    created = publish_override(bclient, home, first.device_id, 0, content(weekend_quota_min=30))
    assert created.status_code == 201, created.text
    beat(bclient, first, fake_clock, 1200)
    beat(bclient, second, fake_clock, 60)

    one, two = connectivity(bclient, home, first), connectivity(bclient, home, second)
    assert (one["latest_effective_revision"], two["latest_effective_revision"]) == (2, 1)
    assert (one["used_today_sec"], one["remaining_today_sec"]) == (1200, 30 * 60 - 1200)
    assert (two["used_today_sec"], two["remaining_today_sec"]) == (60, 180 * 60 - 60)

    listed = bclient.get(f"{API}/children/{home.child_id}/devices", headers=home.session.headers())
    assert listed.status_code == 200, listed.text
    by_id = {d["id"]: d["connectivity"] for d in listed.json()}
    assert by_id[first.device_id] == one
    assert by_id[second.device_id] == two
