"""Golden-dataset report figures (task T214; US11; FR-068 - FR-071, FR-138 - FR-142).

A known dataset over one local week (Europe/Berlin; the clock's local today is 2026-11-29, a
Sunday) drives the four parent reports, and each figure is asserted exactly: daily and weekly
screen time (partial-week day counts), top applications by summed app_stop duration with launch
counts and an alphabetical tie-break, top domains by count, blocked counts per local day, the
DATA / EMPTY / UNAVAILABLE day statuses, a DELETED day from a tombstone and a RETENTION day beyond
90 days (RETENTION winning when both apply), a time-zone change at a day boundary, and
``quota_sec`` null on every row but today's. The service reads only through the five public
adapters (the import-linter boundary, verified by the gate).
"""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API, create_child
from tests.acceptance.test_q05_q07_policies import Agent, apply, enroll_agent, fingerprint
from tests.acceptance.test_q16_reports import (
    midnight,
    parent_report,
    seed_tombstone,
    ts,
    upload_events,
)
from tests.api.devices.conftest import Household

pytestmark = pytest.mark.req(
    "FR-068",
    "FR-069",
    "FR-070",
    "FR-071",
    "FR-138",
    "FR-139",
    "FR-140",
    "FR-142",
)

BERLIN = ZoneInfo("Europe/Berlin")  # the child's zone (create_child default)
MON = dt.date(2026, 11, 23)  # the week Mon 2026-11-23 .. Sun 2026-11-29 (today is the Sunday)
TUE = dt.date(2026, 11, 24)
WED = dt.date(2026, 11, 25)
THU = dt.date(2026, 11, 26)  # made UNAVAILABLE (DELETED) by a tombstone
TODAY = dt.date(2026, 11, 29)
FROM, TO = MON.isoformat(), TODAY.isoformat()


def delete_local_day(db: Any, child_id: str, day: dt.date) -> None:
    """Tombstone exactly the child's local (Berlin) day, so no sliver bleeds into an adjacent
    day — a UTC-midnight range would, and FR-138 would then mark that neighbour UNAVAILABLE too."""
    start = dt.datetime.combine(day, dt.time(0), tzinfo=BERLIN).astimezone(dt.UTC)
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), tzinfo=BERLIN).astimezone(
        dt.UTC
    )
    seed_tombstone(db, child_id, start, end, day)


def enrolled(client: TestClient, home: Household) -> tuple[Agent, dict[str, Any]]:
    agent = enroll_agent(client, home, fingerprint())
    document = apply(
        client, agent
    )  # pin the policy once (a second apply is ignored, anti-rollback)
    return agent, document


def report_usage(client: TestClient, agent: Agent, local_date: dt.date, used_sec: int) -> None:
    body = {
        "applied_effective_revision": agent.state.applied_revision,
        "state": "ACTIVE",
        "agent_version": "1.0.0",
        "usage": {"local_date": local_date.isoformat(), "used_sec": used_sec},
    }
    r = client.post(f"{API}/device/heartbeats", json=body, headers=agent.headers())
    assert r.status_code == 200, r.text


def event(
    agent: Agent, home: Household, kind: str, subject: str, when: dt.date, **extra: Any
) -> dict[str, Any]:
    return {
        "ts": ts(when),
        "device_id": agent.device_id,
        "child_id": home.child_id,
        "type": kind,
        "subject": subject,
        "duration_sec": extra.get("duration_sec", 0),
    }


@pytest.fixture
def golden(bclient: TestClient, home: Household, fake_clock: FakeClock) -> Agent:
    """Seed the week's dataset through two of the child's devices and return device A."""
    a, document = enrolled(bclient, home)
    b, _ = enrolled(bclient, home)
    policy_id = document["source"]["policy_id"]

    # Screen time: A used 3600 s on Tue and 1800 s on Wed and 300 s today; B used 600 s on Tue.
    report_usage(bclient, a, TUE, 3600)
    report_usage(bclient, a, WED, 1800)
    report_usage(bclient, a, TODAY, 300)
    report_usage(bclient, b, TUE, 600)

    # Applications (Tue): minecraft 3000+2000 over two stops with two starts; chrome 5000 over one
    # stop with one start. The summed durations tie at 5000, so chrome sorts before minecraft.
    upload_events(bclient, a, policy_id, [
        event(a, home, "app_start", "minecraft.exe", TUE),
        event(a, home, "app_start", "minecraft.exe", TUE),
        event(a, home, "app_stop", "minecraft.exe", TUE, duration_sec=3000),
        event(a, home, "app_stop", "minecraft.exe", TUE, duration_sec=2000),
        event(a, home, "app_start", "chrome.exe", TUE),
        event(a, home, "app_stop", "chrome.exe", TUE, duration_sec=5000),
    ])  # fmt: skip
    # Domains (Tue): youtube.com three lookups, example.org one.
    upload_events(bclient, a, policy_id, [
        event(a, home, "domain_query", "youtube.com", TUE),
        event(a, home, "domain_query", "youtube.com", TUE),
        event(a, home, "domain_query", "youtube.com", TUE),
        event(a, home, "domain_query", "example.org", TUE),
    ])  # fmt: skip
    # Blocked: two apps on Tue, one domain on Wed.
    upload_events(bclient, a, policy_id, [
        event(a, home, "blocked_app", "game.exe", TUE),
        event(a, home, "blocked_app", "game.exe", TUE),
        event(a, home, "blocked_domain", "ads.org", WED),  # registrable domain (FR-102)
    ])  # fmt: skip
    return a


# --------------------------------------------------------------------- screen time (FR-068, FR-070)
def test_daily_screen_time_totals_and_day_status(
    bclient: TestClient, home: Household, golden: Agent, db: Any
) -> None:
    delete_local_day(db, home.child_id, THU)
    body = parent_report(
        bclient, home, "screen-time", **{"from": FROM, "to": TO, "period": "daily"}
    ).json()
    rows = {row["bucket_start"]: row for row in body["rows"]}

    assert rows[TUE.isoformat()]["sum_of_devices_sec"] == 4200  # A 3600 + B 600
    assert rows[TUE.isoformat()]["status"] == "DATA"
    tue_used = {d["device_id"]: d["used_sec"] for d in rows[TUE.isoformat()]["per_device"]}
    assert tue_used[golden.device_id] == 3600  # device A
    assert sorted(tue_used.values()) == [600, 3600]  # plus device B
    assert rows[WED.isoformat()]["sum_of_devices_sec"] == 1800
    assert rows[MON.isoformat()]["status"] == "EMPTY"
    assert rows[MON.isoformat()]["sum_of_devices_sec"] == 0
    assert all(row["days_in_range"] == 1 for row in body["rows"])

    thu = rows[THU.isoformat()]
    assert (thu["status"], thu["unavailable_reason"]) == ("UNAVAILABLE", "DELETED")
    assert thu["sum_of_devices_sec"] == 0
    assert thu["per_device"] == []
    assert body["unavailable_days"] == [{"date": THU.isoformat(), "reason": "DELETED"}]


def test_quota_sec_is_null_except_on_todays_row(
    bclient: TestClient, home: Household, golden: Agent
) -> None:
    body = parent_report(
        bclient, home, "screen-time", **{"from": FROM, "to": TO, "period": "daily"}
    ).json()
    rows = {row["bucket_start"]: row for row in body["rows"]}
    for day, row in rows.items():
        for device in row["per_device"]:
            if day == TODAY.isoformat():
                assert device["quota_sec"] is not None  # a governing policy quota for today
            else:
                assert device["quota_sec"] is None


def test_weekly_screen_time_sums_available_days_with_day_count(
    bclient: TestClient, home: Household, golden: Agent, db: Any
) -> None:
    delete_local_day(db, home.child_id, THU)
    body = parent_report(
        bclient, home, "screen-time", **{"from": FROM, "to": TO, "period": "weekly"}
    ).json()
    assert len(body["rows"]) == 1
    row = body["rows"][0]
    assert row["bucket_start"] == MON.isoformat()  # the week's Monday
    assert row["days_in_range"] == 7
    assert row["sum_of_devices_sec"] == 3600 + 1800 + 300 + 600  # Thu (DELETED) adds nothing
    assert all(device["quota_sec"] is None for device in row["per_device"])  # weekly: no quota


# --------------------------------------------------------------------- top apps (FR-068, FR-140)
def test_top_applications_duration_launches_and_alphabetical_tie_break(
    bclient: TestClient, home: Household, golden: Agent
) -> None:
    body = parent_report(bclient, home, "top-applications", **{"from": FROM, "to": TO}).json()
    assert body["metric"] == "APPLICATION_RUNNING_TIME_SEC"
    assert body["items"] == [
        {"application": "chrome.exe", "running_time_sec": 5000, "launches": 1},
        {"application": "minecraft.exe", "running_time_sec": 5000, "launches": 2},
    ]


# --------------------------------------------------------------------- top domains (FR-071)
def test_top_domains_counts_never_time(bclient: TestClient, home: Household, golden: Agent) -> None:
    body = parent_report(bclient, home, "top-domains", **{"from": FROM, "to": TO}).json()
    assert body["metric"] == "DNS_LOOKUP_COUNT"
    assert body["items"] == [
        {"domain": "youtube.com", "lookups": 3},
        {"domain": "example.org", "lookups": 1},
    ]
    assert all("running_time_sec" not in item for item in body["items"])


# --------------------------------------------------------------------- blocked counts (FR-068)
def test_blocked_counts_per_local_day(
    bclient: TestClient, home: Household, golden: Agent, db: Any
) -> None:
    delete_local_day(db, home.child_id, THU)
    body = parent_report(bclient, home, "blocked-counts", **{"from": FROM, "to": TO}).json()
    rows = {row["date"]: row for row in body["rows"]}
    assert (rows[TUE.isoformat()]["blocked_app_events"], rows[TUE.isoformat()]["status"]) == (
        2,
        "DATA",
    )
    assert (rows[WED.isoformat()]["blocked_domain_events"], rows[WED.isoformat()]["status"]) == (
        1,
        "DATA",
    )
    assert rows[MON.isoformat()]["status"] == "EMPTY"
    assert rows[THU.isoformat()]["status"] == "UNAVAILABLE"
    assert body["totals"] == {"blocked_app_events": 2, "blocked_domain_events": 1}


# ----------------------------------- a deletion straddling a local-day boundary (FR-138)
def test_utc_midnight_deletion_marks_both_local_days_unavailable(
    bclient: TestClient, home: Household, db: Any
) -> None:
    """A tombstone aligned to UTC midnight overlaps TWO local days in Asia/Ho_Chi_Minh (UTC+7):
    the day it starts in and the next. A partly-deleted day is unavailable as a whole (FR-138), so
    both local days are UNAVAILABLE / DELETED."""
    kid = create_child(bclient, home.session, time_zone="Asia/Ho_Chi_Minh").json()["id"]
    # One UTC day, [2026-11-24T00:00Z, 2026-11-25T00:00Z), straddles HCM 2026-11-24 (which ends at
    # 2026-11-24T17:00Z) and HCM 2026-11-25 (which starts there).
    utc_t = dt.datetime(2026, 11, 24, tzinfo=dt.UTC)
    seed_tombstone(db, kid, utc_t, utc_t + dt.timedelta(days=1), dt.date(2026, 11, 25))

    body = bclient.get(
        f"{API}/children/{kid}/reports/screen-time",
        params={"from": "2026-11-24", "to": "2026-11-25", "period": "daily"},
        headers=home.session.headers(),
    ).json()
    assert body["time_zone"] == "Asia/Ho_Chi_Minh"
    assert body["unavailable_days"] == [
        {"date": "2026-11-24", "reason": "DELETED"},
        {"date": "2026-11-25", "reason": "DELETED"},
    ]
    assert [(r["bucket_start"], r["status"], r["unavailable_reason"]) for r in body["rows"]] == [
        ("2026-11-24", "UNAVAILABLE", "DELETED"),
        ("2026-11-25", "UNAVAILABLE", "DELETED"),
    ]


# --------------------------------------------------------------------- retention (FR-138)
def test_retention_day_is_unavailable(bclient: TestClient, home: Household, golden: Agent) -> None:
    old = (TODAY - dt.timedelta(days=91)).isoformat()  # > 90 days before today
    body = parent_report(
        bclient, home, "screen-time", **{"from": old, "to": old, "period": "daily"}
    ).json()
    assert body["unavailable_days"] == [{"date": old, "reason": "RETENTION"}]


def test_retention_wins_over_deleted(
    bclient: TestClient, home: Household, golden: Agent, db: Any
) -> None:
    old = TODAY - dt.timedelta(days=91)
    seed_tombstone(db, home.child_id, None, midnight(old + dt.timedelta(days=1)), old)
    body = parent_report(
        bclient,
        home,
        "screen-time",
        **{"from": old.isoformat(), "to": old.isoformat(), "period": "daily"},
    ).json()
    assert body["unavailable_days"] == [{"date": old.isoformat(), "reason": "RETENTION"}]


# --------------------------------------------------------------------- time-zone bucketing (FR-139)
def test_event_buckets_into_the_childs_local_day(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    agent, document = enrolled(bclient, home)
    policy_id = document["source"]["policy_id"]
    # 23:30 UTC on Tue is 00:30 Wed in Berlin (UTC+1): the lookup belongs to Wed locally.
    batch_event = {
        "ts": "2026-11-24T23:30:00Z",
        "device_id": agent.device_id,
        "child_id": home.child_id,
        "type": "domain_query",
        "subject": "example.org",
        "duration_sec": 0,
    }
    upload_events(bclient, agent, policy_id, [batch_event])
    tue_only = parent_report(
        bclient, home, "top-domains", **{"from": TUE.isoformat(), "to": TUE.isoformat()}
    ).json()
    wed_only = parent_report(
        bclient, home, "top-domains", **{"from": WED.isoformat(), "to": WED.isoformat()}
    ).json()
    assert tue_only["items"] == []  # not bucketed into Tue
    assert wed_only["items"] == [{"domain": "example.org", "lookups": 1}]  # Wed, local
