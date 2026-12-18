"""``Device.connectivity``: online, offline and stale (US9.1, US9.2; FR-045 - FR-047).

User Story 9 is delivered by reference (spec, User Story 9 "Status"): these tests prove its first
two scenarios on the behaviour US2 and US3 delivered.

- After a heartbeat the device is online and not stale, with the heartbeat's time, its reported
  state, its applied revision and today's usage (US9.1).
- Online is derived, never stored: a heartbeat in the last 180 s (FR-046). At 180 s without one
  the device is offline and its last-known values are marked stale and kept as they were (US9.2).
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.api.devices.conftest import EnrolledDevice, Household
from tests.api.devices.test_device_connectivity import beat, connectivity, enrolled

pytestmark = [pytest.mark.api, pytest.mark.req("FR-045", "FR-046", "FR-047")]


def at(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value)


def test_after_a_heartbeat_the_device_is_online_with_what_it_reported(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device: EnrolledDevice = enrolled(bclient, home)
    beat(bclient, device, fake_clock, 600)
    seen: Any = connectivity(bclient, home, device)
    assert (seen["online"], seen["stale"]) == (True, False)
    assert at(seen["last_heartbeat_at"]) == fake_clock.now()
    assert seen["reported_state"] == "ACTIVE"
    assert seen["applied_effective_revision"] == 1
    assert seen["used_today_sec"] == 600


def test_without_a_heartbeat_for_180_seconds_it_is_offline_and_its_values_stale_but_kept(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    beat(bclient, device, fake_clock, 600)
    sent = fake_clock.now()

    fake_clock.advance(seconds=179)
    assert connectivity(bclient, home, device)["online"] is True  # within the window

    fake_clock.advance(seconds=1)  # 180 s: three missed 60-second heartbeats
    seen = connectivity(bclient, home, device)
    assert (seen["online"], seen["stale"]) == (False, True)
    # The last-known values are kept as they were, only marked stale.
    assert at(seen["last_heartbeat_at"]) == sent
    assert seen["reported_state"] == "ACTIVE"
    assert seen["applied_effective_revision"] == 1
    assert seen["used_today_sec"] == 600
