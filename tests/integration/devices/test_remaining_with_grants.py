"""Executed grants in the device read model (tasks T381, T382; FR-117; spec US6.18; research
R-74).

``remaining_today_sec = max(0, quota_sec + granted_sec - used_sec)``, where ``granted_sec`` is
900 s for each ``EXECUTED`` ``GRANT_EXTRA_TIME`` of **that device** created on the child's
current local date. Grants add up with no cap; any other status, or a grant of another local
date, adds nothing. The local date follows the child's time zone, across midnight and a DST
change. (The contract requires both quotas, 0 - 1440, so ``null`` does not arise here.)
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API, PASSWORD, sign_in
from tests.api.commands.conftest import issue
from tests.api.devices.conftest import EnrolledDevice, Household, enroll_new, get_device
from tests.api.devices.test_device_connectivity import beat
from tests.api.policies.conftest import content, publish

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-117")]

WEEKEND, WEEKDAY = 180 * 60, 120 * 60  # the default quotas, in seconds
GRANT = 15 * 60
# Sunday 29 March 2026: Berlin moves from CET to CEST at 02:00 local.
DST_SUNDAY_START = dt.datetime(2026, 3, 28, 23, 30, tzinfo=dt.UTC)  # 00:30 CET Sunday


def enrolled(client: TestClient, household: Household) -> EnrolledDevice:
    return enroll_new(client, household, fingerprint=f"fp-{uuid.uuid4().hex}")


def signed_in_again(app: Any, household: Household) -> Household:
    """After a jump of hours the parent's earlier session has timed out."""
    return Household(sign_in(app, "parent@example.test", PASSWORD), household.child_id)


def remaining(client: TestClient, household: Household, device: EnrolledDevice) -> Any:
    response = get_device(client, household, device.device_id)
    assert response.status_code == 200, response.text
    return response.json()["connectivity"]["remaining_today_sec"]


def grant(
    client: TestClient,
    household: Household,
    device: EnrolledDevice,
    *,
    outcome: str | None = "EXECUTED",
) -> str:
    """Issue a grant; with an outcome, the agent reports it."""
    issued = issue(client, household.session, device.device_id, "GRANT_EXTRA_TIME")
    assert issued.status_code == 201, issued.text
    command_id: str = issued.json()["id"]
    if outcome is not None:
        body: dict[str, Any] = {"outcome": outcome, "executed_at": "2026-11-29T08:00:01.000Z"}
        if outcome == "FAILED":
            body["failure_code"] = "ENFORCEMENT_ERROR"
        reported = client.post(
            f"{API}/device/commands/{command_id}/results",
            json=body,
            headers={"Authorization": f"Bearer {device.access_token}"},
        )
        assert reported.status_code == 200, reported.text
    return command_id


# ----------------------------------------------------------------------------- additions
def test_an_executed_grant_adds_15_minutes_to_its_device_only(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device, other = enrolled(bclient, home), enrolled(bclient, home)
    beat(bclient, device, fake_clock, 600)
    grant(bclient, home, device)
    assert remaining(bclient, home, device) == WEEKEND + GRANT - 600
    assert remaining(bclient, home, other) == WEEKEND  # the same child's other device


def test_grants_add_up_with_no_cap(bclient: TestClient, home: Household) -> None:
    device = enrolled(bclient, home)
    for _ in range(2):
        grant(bclient, home, device)
    assert remaining(bclient, home, device) == WEEKEND + 2 * GRANT
    for _ in range(4):
        grant(bclient, home, device)
    assert remaining(bclient, home, device) == WEEKEND + 6 * GRANT


def test_a_grant_lifts_a_floored_remaining_time(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    assert publish(bclient, home, 1, content(weekend_quota_min=10)).status_code == 201
    beat(bclient, device, fake_clock, 900)  # 15 min used of 10
    assert remaining(bclient, home, device) == 0
    grant(bclient, home, device)
    assert remaining(bclient, home, device) == 600 + GRANT - 900


@pytest.fixture
def dst_sunday(fake_clock: FakeClock) -> FakeClock:
    """Set before the household exists: 00:30 CET on the DST Sunday."""
    fake_clock.set(DST_SUNDAY_START)
    return fake_clock


def test_the_grant_counts_until_the_childs_local_midnight_across_a_dst_change(
    dst_sunday: FakeClock, business_app: Any, bclient: TestClient, home: Household
) -> None:
    fake_clock = dst_sunday
    device = enrolled(bclient, home)
    grant(bclient, home, device)
    fake_clock.set(dt.datetime(2026, 3, 29, 21, 30, tzinfo=dt.UTC))  # 23:30 CEST, still Sunday
    assert remaining(bclient, signed_in_again(business_app, home), device) == WEEKEND + GRANT
    fake_clock.set(dt.datetime(2026, 3, 29, 22, 30, tzinfo=dt.UTC))  # 00:30 CEST on Monday
    assert (
        remaining(bclient, signed_in_again(business_app, home), device) == WEEKDAY
    )  # 23:30 Sunday at a fixed +01:00


# ----------------------------------------------------------------------------- no addition
def test_issued_failed_or_closed_grants_add_nothing(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device = enrolled(bclient, home)
    grant(bclient, home, device, outcome=None)  # PENDING
    grant(bclient, home, device, outcome="FAILED")
    acked = grant(bclient, home, device, outcome=None)
    bclient.post(
        f"{API}/device/commands/{acked}/acknowledgements",
        headers={"Authorization": f"Bearer {device.access_token}"},
    )
    for status, origin in (("EXPIRED", "EXPIRY"), ("SUPERSEDED", "SUPERSEDED")):
        closed = grant(bclient, home, device, outcome=None)
        db.execute(  # grants are never superseded by the API; the reader must not count one
            "UPDATE remote_commands SET status = ?, closed_origin = ?, completed_at = created_at"
            " WHERE id = ?",
            (status, origin, closed),
        )
    assert remaining(bclient, home, device) == WEEKEND


def test_a_grant_of_the_previous_local_day_adds_nothing(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    grant(bclient, home, device)  # Sunday 09:00 in Berlin
    assert remaining(bclient, home, device) == WEEKEND + GRANT
    fake_clock.advance(minutes=16 * 60)  # 01:00 on Monday in Berlin
    assert remaining(bclient, signed_in_again(business_app, home), device) == WEEKDAY
