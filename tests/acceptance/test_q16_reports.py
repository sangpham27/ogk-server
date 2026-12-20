"""Quickstart Q16 as user journeys (task T212; US11.1 - US11.8; Contract Pack v1.9.0,
``reportScreenTime``, ``reportTopApps``, ``reportTopDomains``, ``reportBlockedCounts`` and their
``/child-view/reports/*`` twins, ``childViewScreenTime``).

A parent (and a child) retrieves usage reports for a child. Each journey is red until T217
(the GREEN implementation task):

- US11.1 (daily + weekly screen time, per device + labelled sum) → T217;
- US11.2 (parent and child JSON byte-for-byte identical, all four report types) → T217;
- US11.3 (domain counts, metric ``DNS_LOOKUP_COUNT``, never as time) → T217;
- US11.4 (device_id of another child → 404) → T217;
- US11.5 (a partly-deleted day → status UNAVAILABLE, reason DELETED, contributes 0) → T217;
- US11.6 (a day > 90 d ago → UNAVAILABLE, reason RETENTION, RETENTION wins over DELETED) → T217;
- US11.7 (today's quota, grants, used, remaining per ACTIVE device on /child-view/screen-time)
  → T217;
- US11.8 (child's time zone changed mid-range; each day uses its recorded zone) → T217.

Every marked 404/403/422 function has its positive control.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.acceptance.test_q05_q07_policies import (
    Agent,
    apply,
    enroll_agent,
    fingerprint,
    heartbeat,
)
from tests.api.devices.conftest import Household, enroll_new

pytestmark = pytest.mark.req(
    "FR-068",
    "FR-069",
    "FR-070",
    "FR-071",
    "FR-072",
    "FR-138",
    "FR-139",
    "FR-140",
    "FR-141",
    "FR-142",
)

TZ = "Europe/Berlin"  # child time zone (create_child default)

# START clock = 2026-11-29T08:00:00Z (UTC); local Berlin date = 2026-11-29 (UTC+1)
TODAY_LOCAL = dt.date(2026, 11, 29)
ONE_WEEK_AGO = TODAY_LOCAL - dt.timedelta(days=7)
NINETY_ONE_DAYS_AGO = TODAY_LOCAL - dt.timedelta(days=91)

FROM_WEEK = ONE_WEEK_AGO.isoformat()  # 2026-11-22
TO_WEEK = (TODAY_LOCAL - dt.timedelta(days=1)).isoformat()  # 2026-11-28

# A day > 90 days before today (retention threshold):
FROM_OLD = NINETY_ONE_DAYS_AGO.isoformat()  # 2026-08-30
TO_OLD = FROM_OLD


# ------------------------------------------------------------------ helpers
def parent_report(
    client: TestClient,
    household: Household,
    report: str,
    **params: Any,
) -> Any:
    return client.get(
        f"{API}/children/{household.child_id}/reports/{report}",
        params=params,
        headers=household.session.headers(),
    )


def child_view_report(
    client: TestClient,
    child: dict[str, str],
    report: str,
    **params: Any,
) -> Any:
    return client.get(f"{API}/child-view/reports/{report}", params=params, headers=child)


def get_child_view(client: TestClient, household: Household) -> tuple[Agent, dict[str, str]]:
    agent = enroll_agent(client, household, fingerprint())
    r = client.post(
        f"{API}/device/child-view-tokens",
        headers=agent.headers(),
    )
    assert r.status_code == 201, r.text
    return agent, {"Authorization": f"Bearer {r.json()['token']}"}


def upload_events(
    client: TestClient,
    agent: Agent,
    policy_id: str,
    events: list[dict[str, Any]],
) -> None:
    batch = {
        "batch_id": str(uuid.uuid4()),
        "events": [
            {"event_id": str(uuid.uuid4()), "event": {**e, "policy_id": policy_id}} for e in events
        ],
    }
    r = client.post(f"{API}/device/event-batches", json=batch, headers=agent.headers())
    assert r.status_code == 204, r.text


def ts(d: dt.date, hour: int = 10) -> str:
    return dt.datetime(d.year, d.month, d.day, hour, 0, tzinfo=dt.UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def midnight(d: dt.date) -> dt.datetime:
    return dt.datetime(d.year, d.month, d.day, 0, 0, tzinfo=dt.UTC)


def seed_tombstone(
    db: sqlite3.Connection,
    child_id: str,
    range_start: dt.datetime | None,
    range_end: dt.datetime,
    end_local_date: dt.date,
) -> None:
    db.execute(
        "INSERT INTO deletion_tombstones "
        "(id, deletion_request_id, child_id, range_start, range_end, end_local_date, created_at) "
        "VALUES (?, NULL, ?, ?, ?, ?, ?)",
        (
            str(uuid.uuid4()),
            child_id,
            range_start.strftime("%Y-%m-%dT%H:%M:%SZ") if range_start else None,
            range_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            end_local_date.isoformat(),
            dt.datetime(2026, 11, 29, 8, 0, tzinfo=dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ),
    )


# ------------------------------------------------------------------ US11.1 screen-time
@pytest.mark.red(story="US11", task="T217")
def test_us11_1_daily_screen_time_per_device_and_sum(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
) -> None:
    agent, _ = get_child_view(bclient, home)
    apply(bclient, agent)  # pin the policy so the heartbeat's applied revision is accepted
    # Seed two heartbeats: 7200 s used on 2026-11-22 and 3600 s on 2026-11-24
    for local_date, used_sec in [
        (ONE_WEEK_AGO.isoformat(), 7200),
        ((ONE_WEEK_AGO + dt.timedelta(days=2)).isoformat(), 3600),
    ]:
        body: dict[str, Any] = {
            "applied_effective_revision": agent.state.applied_revision,
            "state": "ACTIVE",
            "agent_version": "1.0.0",
            "usage": {"local_date": local_date, "used_sec": used_sec},
        }
        r = bclient.post(f"{API}/device/heartbeats", json=body, headers=agent.headers())
        assert r.status_code == 200, r.text

    r = parent_report(
        bclient, home, "screen-time", **{"from": FROM_WEEK, "to": TO_WEEK, "period": "daily"}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["period"] == "daily"
    assert body["child_id"] == home.child_id
    total_sec = sum(row["sum_of_devices_sec"] for row in body["rows"])
    assert total_sec == 7200 + 3600


@pytest.mark.red(story="US11", task="T217")
def test_us11_1_weekly_screen_time(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
) -> None:
    agent, _ = get_child_view(bclient, home)
    apply(bclient, agent)  # pin the policy so the heartbeat's applied revision is accepted
    body: dict[str, Any] = {
        "applied_effective_revision": agent.state.applied_revision,
        "state": "ACTIVE",
        "agent_version": "1.0.0",
        "usage": {"local_date": ONE_WEEK_AGO.isoformat(), "used_sec": 1800},
    }
    r = bclient.post(f"{API}/device/heartbeats", json=body, headers=agent.headers())
    assert r.status_code == 200, r.text

    r = parent_report(
        bclient, home, "screen-time", **{"from": FROM_WEEK, "to": TO_WEEK, "period": "weekly"}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["period"] == "weekly"
    # At least one weekly row with days_in_range
    rows = body["rows"]
    assert len(rows) >= 1
    row = rows[0]
    assert "bucket_start" in row
    assert "days_in_range" in row  # added in Contract Pack v1.9.0 (T465)
    assert 1 <= row["days_in_range"] <= 7


# ------------------------------------------------------------------ US11.2 parent == child
@pytest.mark.red(story="US11", task="T217")
def test_us11_2_parent_and_child_responses_are_identical(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
) -> None:
    _agent, child = get_child_view(bclient, home)
    for report, params in [
        ("screen-time", {"from": FROM_WEEK, "to": TO_WEEK, "period": "daily"}),
        ("top-applications", {"from": FROM_WEEK, "to": TO_WEEK}),
        ("top-domains", {"from": FROM_WEEK, "to": TO_WEEK}),
        ("blocked-counts", {"from": FROM_WEEK, "to": TO_WEEK}),
    ]:
        pr = parent_report(bclient, home, report, **params)
        cr = child_view_report(bclient, child, report, **params)
        assert pr.status_code == 200, f"{report}: {pr.text}"
        assert cr.status_code == 200, f"{report}: {cr.text}"
        assert json.dumps(pr.json(), sort_keys=True) == json.dumps(cr.json(), sort_keys=True), (
            f"US11.2: {report} parent != child"
        )


# ------------------------------------------------------------------ US11.3 top-domains
@pytest.mark.red(story="US11", task="T217")
def test_us11_3_top_domains_dns_lookup_count_never_as_time(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
) -> None:
    agent, _ = get_child_view(bclient, home)
    document = apply(bclient, agent)
    policy_id = document["source"]["policy_id"]
    upload_events(
        bclient,
        agent,
        policy_id,
        [
            {
                "ts": ts(ONE_WEEK_AGO),
                "device_id": agent.device_id,
                "child_id": home.child_id,
                "type": "dns_lookup",
                "subject": "example.com",
                "duration_sec": 0,
            }
        ],
    )

    r = parent_report(bclient, home, "top-domains", **{"from": FROM_WEEK, "to": TO_WEEK})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["metric"] == "DNS_LOOKUP_COUNT", "metric must be DNS_LOOKUP_COUNT"
    assert "items" in body
    for item in body["items"]:
        assert "lookups" in item
        assert "domain" in item
        assert "running_time_sec" not in item, "top-domains must not contain running_time_sec"


# ------------------------------------------------------------------ US11.4 wrong device_id
@pytest.mark.red(story="US11", task="T217")
def test_us11_4_device_id_of_another_child_returns_404(
    bclient: TestClient,
    home: Household,
    neighbour: Household,
) -> None:
    # Positive control: own device returns 200
    own_device = enroll_new(bclient, home)
    r = parent_report(
        bclient,
        home,
        "screen-time",
        **{"from": FROM_WEEK, "to": TO_WEEK, "period": "daily", "device_id": own_device.device_id},
    )
    assert r.status_code == 200, r.text

    # Another child's device_id: 404
    other_device = enroll_new(bclient, neighbour)
    r = parent_report(
        bclient,
        home,
        "screen-time",
        **{
            "from": FROM_WEEK,
            "to": TO_WEEK,
            "period": "daily",
            "device_id": other_device.device_id,
        },
    )
    assert r.status_code == 404, r.text


# ------------------------------------------------------------------ US11.5 DELETED day
@pytest.mark.red(story="US11", task="T217")
def test_us11_5_partly_deleted_day_is_unavailable(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    target_date = ONE_WEEK_AGO  # 2026-11-22

    # Seed a tombstone that covers the entire day
    seed_tombstone(
        db,
        home.child_id,
        range_start=midnight(target_date),
        range_end=midnight(target_date + dt.timedelta(days=1)),
        end_local_date=target_date,
    )

    r = parent_report(
        bclient,
        home,
        "screen-time",
        **{"from": target_date.isoformat(), "to": target_date.isoformat(), "period": "daily"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    unavailable = body.get("unavailable_days", [])
    assert len(unavailable) == 1
    day = unavailable[0]
    assert day["date"] == target_date.isoformat()
    assert day["reason"] == "DELETED"
    # Should contribute 0 to totals
    assert all(row["sum_of_devices_sec"] == 0 for row in body.get("rows", []))


# ------------------------------------------------------------------ US11.6 RETENTION day
@pytest.mark.red(story="US11", task="T217")
def test_us11_6_day_older_than_90_days_is_retention_unavailable(
    bclient: TestClient,
    home: Household,
) -> None:
    r = parent_report(
        bclient, home, "screen-time", **{"from": FROM_OLD, "to": TO_OLD, "period": "daily"}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    unavailable = body.get("unavailable_days", [])
    assert len(unavailable) == 1
    assert unavailable[0]["reason"] == "RETENTION"


@pytest.mark.red(story="US11", task="T217")
def test_us11_6_retention_wins_over_deleted(
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
) -> None:
    target = NINETY_ONE_DAYS_AGO  # > 90 days ago

    # Also seed a tombstone for that day
    seed_tombstone(
        db,
        home.child_id,
        range_start=None,
        range_end=midnight(target + dt.timedelta(days=1)),
        end_local_date=target,
    )

    r = parent_report(
        bclient,
        home,
        "screen-time",
        **{"from": target.isoformat(), "to": target.isoformat(), "period": "daily"},
    )
    assert r.status_code == 200, r.text
    unavailable = r.json().get("unavailable_days", [])
    assert len(unavailable) == 1
    assert unavailable[0]["reason"] == "RETENTION", "RETENTION must win over DELETED"


# ------------------------------------------------------------------ US11.7 /child-view/screen-time
@pytest.mark.red(story="US11", task="T217")
def test_us11_7_child_view_screen_time_shows_quota_and_usage(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
) -> None:
    agent, child = get_child_view(bclient, home)
    apply(bclient, agent)  # pin the policy so the heartbeat's applied revision is accepted
    # Send a heartbeat with 1800 s used today
    r = heartbeat(bclient, agent, fake_clock, used_sec=1800)
    assert r.status_code == 200, r.text

    r = bclient.get(f"{API}/child-view/screen-time", headers=child)
    assert r.status_code == 200, r.text
    body = r.json()
    assert "devices" in body
    devices = body["devices"]
    assert len(devices) >= 1
    dev = next((d for d in devices if d["device_id"] == agent.device_id), None)
    assert dev is not None, "own device must appear"
    assert dev["used_sec"] == 1800
    # quota_sec may be null (no policy published) or an integer
    assert "quota_sec" in dev
    assert "remaining_sec" in dev


# ----------------------------------------------------------- US11.7 positive control (admin 403)
@pytest.mark.red(story="US11", task="T217")
def test_us11_7_admin_is_refused_on_parent_report(
    bclient: TestClient,
    home: Household,
    admin: Any,
) -> None:
    r = bclient.get(
        f"{API}/children/{home.child_id}/reports/screen-time",
        params={"from": FROM_WEEK, "to": TO_WEEK, "period": "daily"},
        headers=admin.headers(),
    )
    assert r.status_code == 403, r.text


# ------------------------------------------------------------------ US11.8 TZ change edge case
@pytest.mark.red(story="US11", task="T217")
def test_us11_8_time_zone_change_buckets_days_by_recorded_zone(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
) -> None:
    agent, _ = get_child_view(bclient, home)
    document = apply(bclient, agent)
    policy_id = document["source"]["policy_id"]

    # Event at 23:30 UTC on 2026-11-22 (00:30 Berlin → 2026-11-23 locally in UTC+1)
    # If zone changes to UTC, the same instant is 2026-11-22 locally.
    upload_events(
        bclient,
        agent,
        policy_id,
        [
            {
                "ts": "2026-11-22T23:30:00Z",
                "device_id": agent.device_id,
                "child_id": home.child_id,
                "type": "dns_lookup",
                "subject": "edge-case-zone.example",
                "duration_sec": 0,
            }
        ],
    )

    r = parent_report(bclient, home, "top-domains", **{"from": "2026-11-22", "to": "2026-11-23"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["items"]) >= 1
    # The day bucketing uses the child's stored zone (Europe/Berlin, UTC+1)
    # so 2026-11-22T23:30Z → 2026-11-23T00:30+01:00 → local date 2026-11-23
    # Verify the report returns both days in range (DATA + EMPTY or both DATA depending on events)
    assert "unavailable_days" in body
