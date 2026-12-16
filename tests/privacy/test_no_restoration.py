"""Deleted data never comes back through late sync (task T181; FR-082, FR-127; research R-90;
spec US8.7, US8.8).

- An event whose ``ts`` lies in a tombstone of its child (``[range_start or the beginning,
  range_end]``) is ``DISCARDED`` ``DELETED_RANGE`` and not stored (T413). The check runs after the
  duplicate and retention checks: a re-upload stays ``DUPLICATE`` and an old event stays
  ``RETENTION_EXPIRED`` (regressions, already true).
- Heartbeat usage and backfill for a covered past date are discarded (T191), except the
  deletion day while it is still today in the child's time zone: accepted and raised as before
  (a regression, already true). When that day ends, ``privacy_deletions`` deletes its rows and
  sets ``deletion_tombstones.end_day_cleared_at``; every later report for the date is discarded,
  backfill included (T191). Checked for a zone ahead of UTC and one behind.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.api.devices.conftest import Household
from tests.api.privacy.conftest import request_deletion
from tests.integration.activity.conftest import Device, entries, ingest, new_device, outcomes

pytestmark = [pytest.mark.privacy, pytest.mark.req("FR-082", "FR-127", "SC-009")]

BERLIN = ZoneInfo("Europe/Berlin")  # the child's zone (tests._support.accounts.create_child)


@pytest.fixture
def device(bclient: TestClient, home: Household) -> Device:
    return new_device(bclient, home)


def stamp(instant: dt.datetime) -> str:
    return instant.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def delete_all(app: Any, client: TestClient, household: Household) -> None:
    response = request_deletion(client, household.session, household.child_id)
    assert response.status_code == 202, response.text
    assert app.state.container.jobs.run_once("privacy_deletions")


def run_job(app: Any) -> None:
    assert app.state.container.jobs.run_once("privacy_deletions")


def events(db: sqlite3.Connection, child_id: str) -> int:
    query = "SELECT count(*) FROM activity_events WHERE child_id = ?"
    return int(db.execute(query, (child_id,)).fetchone()[0])


def usage(db: sqlite3.Connection, device_id: str) -> dict[str, int]:
    query = "SELECT local_date, used_sec FROM device_daily_usage WHERE device_id = ?"
    return {str(d): int(u) for d, u in db.execute(query, (device_id,)).fetchall()}


def beat(
    client: TestClient,
    device: Device,
    day: dt.date,
    used_sec: int,
    backfill: list[tuple[dt.date, int]] | None = None,
) -> None:
    body: dict[str, Any] = {
        "applied_effective_revision": device.agent.state.applied_revision,
        "state": "ACTIVE",
        "agent_version": "1.0.0",
        "usage": {"local_date": day.isoformat(), "used_sec": used_sec},
    }
    if backfill:
        body["usage_backfill"] = [{"local_date": d.isoformat(), "used_sec": s} for d, s in backfill]
    response = client.post(f"{API}/device/heartbeats", json=body, headers=device.agent.headers())
    assert response.status_code == 200, response.text


def local_day(clock: FakeClock, zone: ZoneInfo) -> dt.date:
    return clock.now().astimezone(zone).date()


def after_local_midnight(
    client: TestClient, device: Device, clock: FakeClock, zone: ZoneInfo
) -> None:
    """Move past the child's next local midnight; the agent refreshes its expired token."""
    local = clock.now().astimezone(zone)
    midnight = dt.datetime.combine(local.date() + dt.timedelta(days=1), dt.time(), zone)
    clock.advance(seconds=(midnight - clock.now()).total_seconds() + 60)
    state = device.agent.state
    response = client.post(
        f"{API}/device/tokens/refresh",
        json={
            "device_id": device.device_id,
            "refresh_token": state.refresh_token,
            "device_fingerprint": state.fingerprint,
        },
    )
    assert response.status_code == 200, response.text
    state.access_token = device.agent.access_token = response.json()["access_token"]
    state.refresh_token = response.json()["refresh_token"]


def cleared(db: sqlite3.Connection) -> list[str | None]:
    return [r[0] for r in db.execute("SELECT end_day_cleared_at FROM deletion_tombstones")]


# ----------------------------------------------------------------------------- events
def test_an_event_inside_a_deleted_range_is_discarded_and_not_stored(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    delete_all(business_app, bclient, home)
    inside = device.event(fake_clock, ts=stamp(fake_clock.now() - dt.timedelta(hours=1)))
    edge = device.event(fake_clock, ts=stamp(fake_clock.now()))  # range_end itself
    fake_clock.advance(seconds=5)
    later = device.event(fake_clock, ts=stamp(fake_clock.now()))
    result = ingest(business_app, device, entries(inside, edge, later))
    assert outcomes(result) == [
        ("DISCARDED", "DELETED_RANGE"),
        ("DISCARDED", "DELETED_RANGE"),
        ("ACCEPTED", None),
    ]
    assert events(db, home.child_id) == 1
    # Recorded like any discarded event, so a replay is a duplicate.
    replay = ingest(business_app, device, [(result.results[0].event_id, inside)])
    assert outcomes(replay) == [("DUPLICATE", None)]


def test_an_event_before_a_ranges_start_is_still_accepted(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    now = fake_clock.now()
    body = {
        "range_start": (now - dt.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "range_end": (now - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
    }
    assert request_deletion(bclient, home.session, home.child_id, body).status_code == 202
    run_job(business_app)
    result = ingest(
        business_app,
        device,
        entries(
            device.event(fake_clock, ts=stamp(now - dt.timedelta(days=3))),
            device.event(fake_clock, ts=stamp(now - dt.timedelta(days=1, hours=12))),
            device.event(fake_clock, ts=stamp(now - dt.timedelta(hours=12))),
        ),
    )
    assert outcomes(result) == [
        ("ACCEPTED", None),
        ("DISCARDED", "DELETED_RANGE"),
        ("ACCEPTED", None),
    ]
    assert events(db, home.child_id) == 2


def test_a_duplicate_and_an_expired_event_keep_their_outcomes(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    first = entries(device.event(fake_clock, ts=stamp(fake_clock.now() - dt.timedelta(hours=1))))
    assert outcomes(ingest(business_app, device, first)) == [("ACCEPTED", None)]
    delete_all(business_app, bclient, home)
    assert events(db, home.child_id) == 0
    old = device.event(fake_clock, ts=stamp(fake_clock.now() - dt.timedelta(days=95)))
    again = ingest(business_app, device, [*first, *entries(old)])
    assert outcomes(again) == [("DUPLICATE", None), ("DISCARDED", "RETENTION_EXPIRED")]
    assert events(db, home.child_id) == 0


# ----------------------------------------------------------------------------- usage
def test_usage_for_a_covered_past_date_is_discarded(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    today = local_day(fake_clock, BERLIN)
    yesterday = today - dt.timedelta(days=1)
    delete_all(business_app, bclient, home)
    beat(bclient, device, today, 300, backfill=[(yesterday, 600)])
    assert usage(db, device.device_id) == {today.isoformat(): 300}


def test_the_deletion_day_is_accepted_and_raised_while_it_is_today(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    today = local_day(fake_clock, BERLIN)
    beat(bclient, device, today, 900)
    delete_all(business_app, bclient, home)
    assert usage(db, device.device_id) == {today.isoformat(): 900}  # kept: today's counter
    fake_clock.advance(minutes=5)
    beat(bclient, device, today, 1200)
    assert usage(db, device.device_id) == {today.isoformat(): 1200}  # raised as before


def test_when_the_deletion_day_ends_its_usage_goes_and_never_returns(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    day = local_day(fake_clock, BERLIN)
    beat(bclient, device, day, 900)
    delete_all(business_app, bclient, home)
    assert cleared(db) == [None]
    after_local_midnight(bclient, device, fake_clock, BERLIN)
    run_job(business_app)
    assert usage(db, device.device_id) == {}
    (when,) = cleared(db)
    assert when is not None
    tomorrow = day + dt.timedelta(days=1)
    beat(bclient, device, tomorrow, 60, backfill=[(day, 1500)])  # backfill of the deleted day
    assert usage(db, device.device_id) == {tomorrow.isoformat(): 60}


@pytest.mark.parametrize("zone_name", ["Pacific/Kiritimati", "America/Los_Angeles"])
def test_the_deletion_day_follows_the_childs_time_zone(  # noqa: PLR0917
    business_app: Any,
    bclient: TestClient,
    home: Household,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    zone_name: str,
) -> None:
    zone = ZoneInfo(zone_name)  # UTC+14 (ahead) and UTC-8 (behind)
    db.execute("UPDATE children SET time_zone = ? WHERE id = ?", (zone_name, home.child_id))
    day = local_day(fake_clock, zone)
    delete_all(business_app, bclient, home)
    end_local = db.execute("SELECT end_local_date FROM deletion_tombstones").fetchone()[0]
    assert end_local == day.isoformat()
    beat(bclient, device, day, 300, backfill=[(day - dt.timedelta(days=1), 600)])
    assert usage(db, device.device_id) == {day.isoformat(): 300}
    after_local_midnight(bclient, device, fake_clock, zone)
    run_job(business_app)
    assert usage(db, device.device_id) == {}
    beat(bclient, device, day + dt.timedelta(days=1), 30, backfill=[(day, 900)])
    assert usage(db, device.device_id) == {(day + dt.timedelta(days=1)).isoformat(): 30}
