"""Heartbeat state and per-device daily usage (task T105; FR-027, FR-028, FR-093, FR-094; R-25,
R-45; data-model.md ``device_status``, ``device_daily_usage``).

``RecordHeartbeatState`` runs inside the heartbeat's unit of work:

- ``device_status`` is overwritten with the reported state, the applied revision and the time;
- ``device_daily_usage.used_sec`` is max-merged per ``(device, local_date)``: a repeated, lower
  or out-of-order report never lowers the stored value (an agent restart cannot erase usage);
- ``local_date`` is the child's local date (time zone of the child, DST-safe). Entries dated
  outside child-local today - 7 .. today + 1 are dropped silently, the rest is stored;
- ``validate`` refuses the whole heartbeat before anything is written: ``used_sec`` outside
  0 - 86 400 names the entry (``usage.used_sec``, ``usage_backfill[i].used_sec``), and more than
  7 backfill entries names ``usage_backfill``;
- each device has its own values, also for two devices of one child.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.devices.application.record_heartbeat import (
    HeartbeatState,
    UsageReport,
)
from ogk.platform.clock import FakeClock
from ogk.shared.domain.errors import ValidationFailed
from tests.api.devices.conftest import EnrolledDevice, Household, enroll_new

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-027", "FR-028", "FR-093", "FR-094"),
]

BERLIN = "Europe/Berlin"  # the child's time zone (tests._support.accounts.create_child)


def device(client: TestClient, household: Household) -> EnrolledDevice:
    return enroll_new(client, household, fingerprint=f"fp-{uuid.uuid4().hex}")


def beat(
    usage: tuple[str, int],
    *backfill: tuple[str, int],
    state: str = "ACTIVE",
    applied: int = 1,
) -> HeartbeatState:
    def report(entry: tuple[str, int]) -> UsageReport:
        return UsageReport(dt.date.fromisoformat(entry[0]), entry[1])

    return HeartbeatState(
        reported_state=state,
        applied_effective_revision=applied,
        agent_version="1.0.0-sim",
        usage=report(usage),
        backfill=tuple(report(e) for e in backfill),
    )


def record(app: Any, household: Household, enrolled: EnrolledDevice, state: HeartbeatState) -> Any:
    container = app.state.container
    service = container.business.devices.record_heartbeat
    service.validate(state)
    return container.uow.run(
        lambda uow: service.record(
            uow,
            device_id=uuid.UUID(enrolled.device_id),
            parent_id=household.session.user_id,
            child_id=uuid.UUID(household.child_id),
            state=state,
        )
    )


def usage(db: sqlite3.Connection, enrolled: EnrolledDevice) -> dict[str, int]:
    rows = db.execute(
        "SELECT local_date, used_sec FROM device_daily_usage WHERE device_id = ?",
        (enrolled.device_id,),
    )
    return {str(day): int(sec) for day, sec in rows}


# ----------------------------------------------------------------------------- status
def test_the_status_is_overwritten_by_each_heartbeat(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    enrolled = device(bclient, home)
    record(business_app, home, enrolled, beat(("2026-11-29", 60), state="ACTIVE", applied=1))
    fake_clock.advance(minutes=1)
    record(business_app, home, enrolled, beat(("2026-11-29", 120), state="QUOTA_LOCKED", applied=3))
    row = db.execute(
        "SELECT reported_state, applied_effective_revision, last_heartbeat_at FROM device_status"
        " WHERE device_id = ?",
        (enrolled.device_id,),
    ).fetchone()
    assert row[:2] == ("QUOTA_LOCKED", 3)
    assert str(row[2]).startswith("2026-11-29T08:01")


# ----------------------------------------------------------------------------- max-merge
def test_usage_is_max_merged_per_device_and_day(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    enrolled = device(bclient, home)
    for used in (600, 300, 600, 900, 0):  # a restart reporting less never lowers the value
        record(business_app, home, enrolled, beat(("2026-11-29", used)))
    assert usage(db, enrolled) == {"2026-11-29": 900}


def test_out_of_order_backfill_keeps_the_maximum(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    enrolled = device(bclient, home)
    record(business_app, home, enrolled, beat(("2026-11-29", 10), ("2026-11-26", 1000)))
    record(business_app, home, enrolled, beat(("2026-11-29", 20), ("2026-11-26", 800)))
    record(business_app, home, enrolled, beat(("2026-11-29", 15), ("2026-11-27", 50)))
    assert usage(db, enrolled) == {"2026-11-29": 20, "2026-11-26": 1000, "2026-11-27": 50}


# ----------------------------------------------------------------------------- window
def test_dates_outside_the_window_are_dropped_silently(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    """START is 2026-11-29 08:00 UTC, 09:00 in Berlin: today is 29 November."""
    enrolled = device(bclient, home)
    result = record(
        business_app,
        home,
        enrolled,
        beat(("2026-11-30", 5), ("2026-11-22", 7), ("2026-11-21", 8), ("2026-12-01", 9)),
    )
    assert usage(db, enrolled) == {"2026-11-30": 5, "2026-11-22": 7}
    assert sorted(str(d) for d in result.dropped) == ["2026-11-21", "2026-12-01"]


@pytest.mark.parametrize(
    ("now_utc", "kept", "dropped"),
    [
        # 23:30 UTC on 28 March is 00:30 in Berlin on 29 March, the day DST starts: a UTC
        # window would accept 21 March and refuse 30 March.
        ("2026-03-28T23:30:00+00:00", ["2026-03-22", "2026-03-30"], ["2026-03-21", "2026-03-31"]),
        # 22:30 UTC on 25 October is 23:30 in Berlin (CET, after the DST end that day).
        ("2026-10-25T22:30:00+00:00", ["2026-10-18", "2026-10-26"], ["2026-10-17", "2026-10-27"]),
    ],
)
def test_the_window_uses_the_childs_local_date_across_dst(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    now_utc: str,
    kept: list[str],
    dropped: list[str],
) -> None:
    enrolled = device(bclient, home)
    fake_clock.set(dt.datetime.fromisoformat(now_utc))
    entries = [(day, 100 + n) for n, day in enumerate(sorted(kept + dropped))]
    record(business_app, home, enrolled, beat(entries[0], *entries[1:]))
    assert sorted(usage(db, enrolled)) == kept


# ----------------------------------------------------------------------------- validation
@pytest.mark.parametrize(
    ("state", "fields"),
    [
        (beat(("2026-11-29", -1)), ["usage.used_sec"]),
        (beat(("2026-11-29", 86_401)), ["usage.used_sec"]),
        (
            beat(("2026-11-29", 0), ("2026-11-28", 86_400), ("2026-11-27", 86_401)),
            ["usage_backfill[1].used_sec"],
        ),
        (
            beat(("2026-11-29", 0), *[(f"2026-11-{d:02d}", 1) for d in range(20, 28)]),
            ["usage_backfill"],
        ),
    ],
)
def test_an_invalid_entry_refuses_the_whole_heartbeat(
    business_app: Any, state: HeartbeatState, fields: list[str]
) -> None:
    service = business_app.state.container.business.devices.record_heartbeat
    with pytest.raises(ValidationFailed) as refused:
        service.validate(state)
    assert [d["field"] for d in refused.value.details] == fields


def test_the_boundaries_are_accepted(business_app: Any) -> None:
    service = business_app.state.container.business.devices.record_heartbeat
    full = [(f"2026-11-{d:02d}", 86_400) for d in range(21, 28)]
    service.validate(beat(("2026-11-29", 0), *full))


# ----------------------------------------------------------------------------- per device
def test_two_devices_of_one_child_keep_their_own_values(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    first, second = device(bclient, home), device(bclient, home)
    record(business_app, home, first, beat(("2026-11-29", 1200), ("2026-11-28", 300)))
    record(business_app, home, second, beat(("2026-11-29", 60)))
    assert usage(db, first) == {"2026-11-29": 1200, "2026-11-28": 300}
    assert usage(db, second) == {"2026-11-29": 60}
