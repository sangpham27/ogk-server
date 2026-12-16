"""``retention_activity`` deletes activity older than 90 days (tasks T358, T359; FR-078;
research R-62, R-67). Story 8 (T180; R-95) extends it with daily usage.

- events with ``ts`` and sync records with ``event_ts`` older than 90 days are deleted, newer
  ones kept, in chunks of 1 000 rows per transaction;
- the job's lease prevents an overlapping run;
- each run writes one structured log entry: actor ``SYSTEM``, origin ``job:retention_activity``,
  run time and deleted counts, no source address and no content; no audit record is written;
- daily usage with ``local_date < today_utc - 91 days`` is deleted (every time zone's day ended
  more than 90 days ago), the day after kept, in the same chunks; the log entry gains its count.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
import sqlite3
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.platform.jobs import CancelToken
from ogk.platform.logging import JsonFormatter
from tests.acceptance.test_q05_q07_policies import heartbeat
from tests.acceptance.test_q13_q19_privacy import seed_usage, usage_dates
from tests.api.devices.conftest import Household
from tests.integration.activity.conftest import Device, entries, ingest, new_device, stamp

pytestmark = [pytest.mark.privacy, pytest.mark.req("FR-078", "SC-008")]

JOB = "retention_activity"
SUBJECT = "zqretainedsubject.exe"


@pytest.fixture
def device(bclient: TestClient, home: Household) -> Device:
    return new_device(bclient, home)


class Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def runs(self) -> list[dict[str, Any]]:
        lines = [JsonFormatter().format(r) for r in self.records if r.msg == "retention run"]
        return [json.loads(line) for line in lines]


@pytest.fixture
def logs() -> Iterator[Records]:
    handler = Records()
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def ago(clock: FakeClock, days: int) -> str:
    return stamp(clock.now() - dt.timedelta(days=days))


def remaining(db: sqlite3.Connection) -> tuple[list[str], list[str]]:
    events = [r[0] for r in db.execute("SELECT ts FROM activity_events ORDER BY ts")]
    sync = [r[0] for r in db.execute("SELECT event_ts FROM event_sync_records ORDER BY event_ts")]
    return events, sync


def run(app: Any) -> bool:
    ran: bool = app.state.container.jobs.run_once(JOB)
    return ran


def test_activity_older_than_90_days_is_deleted_and_newer_is_kept(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    items = entries(
        device.event(fake_clock, ts=ago(fake_clock, 80)),
        device.event(fake_clock, ts=ago(fake_clock, 1)),
        device.event(fake_clock, ts=ago(fake_clock, 100)),  # DISCARDED: a sync record only
    )
    ingest(business_app, device, items)
    fake_clock.advance(days=11)  # the 80-day event is now 91 days old, the other 12
    assert run(business_app)
    events, sync = remaining(db)
    assert len(events) == 1
    assert len(sync) == 1
    assert events[0][:10] == sync[0][:10] == ago(fake_clock, 12)[:10]
    # Exactly 90 days old is kept: the rule is strictly older.
    boundary = entries(device.event(fake_clock, ts=ago(fake_clock, 85)))
    ingest(business_app, device, boundary)
    fake_clock.advance(days=5)
    assert run(business_app)
    assert len(remaining(db)[0]) == 2


def test_rows_are_deleted_in_chunks_of_1000_per_transaction(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    for _ in range(5):
        ingest(business_app, device, entries(*(device.event(fake_clock) for _ in range(460))))
    fake_clock.advance(days=91)
    activity = business_app.state.container.business.activity
    real = activity.retention.ctx.events
    calls: list[list[tuple[str, int, int]]] = []

    class Spy:
        def __init__(self, uow: Any) -> None:
            self._store = real(uow)
            self.calls: list[tuple[str, int, int]] = []
            calls.append(self.calls)

        def __getattr__(self, name: str) -> Any:
            method = getattr(self._store, name)

            def recorded(cutoff: dt.datetime, limit: int) -> int:
                deleted: int = method(cutoff, limit)
                self.calls.append((name, limit, deleted))
                return deleted

            return recorded

    retention = type(activity.retention)(dataclasses.replace(activity.retention.ctx, events=Spy))
    retention.run(CancelToken())
    used = [c for c in calls if c]
    assert all(len(c) == 1 for c in used), "one chunk per transaction"
    flat = [c[0] for c in used]
    assert {limit for _, limit, _ in flat} == {1000}
    assert [n for name, _, n in flat if name == "delete_events_before"] == [1000, 1000, 300]
    assert [n for name, _, n in flat if name == "delete_sync_records_before"] == [1000, 1000, 300]
    assert remaining(db) == ([], [])


def test_the_lease_prevents_an_overlapping_run(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    ingest(business_app, device, entries(device.event(fake_clock, ts=ago(fake_clock, 80))))
    fake_clock.advance(days=11)
    jobs = business_app.state.container.jobs
    assert jobs.try_acquire(JOB)  # another run holds the lease
    assert run(business_app) is False
    assert len(remaining(db)[0]) == 1
    jobs.release(JOB)
    assert run(business_app)
    assert remaining(db) == ([], [])


def test_each_run_writes_one_log_entry_without_address_or_content(
    business_app: Any, device: Device, fake_clock: FakeClock, logs: Records
) -> None:
    items = entries(
        device.event(fake_clock, ts=ago(fake_clock, 80), subject=SUBJECT),
        device.event(fake_clock, ts=ago(fake_clock, 1), subject=SUBJECT),
        device.event(fake_clock, ts=ago(fake_clock, 100), subject=SUBJECT),
    )
    ingest(business_app, device, items)
    fake_clock.advance(days=11)
    assert run(business_app)
    assert run(business_app)
    first, second = logs.runs()
    assert first["job"] == JOB
    assert first["details"] == {
        "actor": "SYSTEM",
        "origin": "job:retention_activity",
        "run_at": fake_clock.now().isoformat(),
        "deleted_events": 1,
        "deleted_sync_records": 2,
        "deleted_usage": 0,
    }
    assert first["count"] == 3
    assert second["details"]["deleted_events"] == second["details"]["deleted_sync_records"] == 0
    for line in (first, second):
        text = json.dumps(line)
        assert SUBJECT not in text
        assert not any(word in text.lower() for word in ("address", "client_ip", "remote"))


def test_no_audit_record_is_written_and_daily_usage_is_untouched(
    business_app: Any,
    bclient: TestClient,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    assert heartbeat(bclient, device.agent, fake_clock, used_sec=900).status_code == 200
    ingest(business_app, device, entries(device.event(fake_clock, ts=ago(fake_clock, 80))))
    fake_clock.advance(days=11)

    def snapshot() -> tuple[Any, ...]:
        tables = (
            "policy_audit_records",
            "household_audit_records",
            "admin_audit_records",
            "security_events",
        )
        counts = tuple(db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables)  # noqa: S608
        usage = db.execute("SELECT * FROM device_daily_usage ORDER BY 1, 2").fetchall()
        return counts, usage

    before = snapshot()
    assert before[1], "the heartbeat stored a usage day"
    assert run(business_app)
    assert snapshot() == before
    assert remaining(db) == ([], [])


# ----------------------------------------------------------------------------- daily usage (US8)
def test_daily_usage_older_than_91_days_is_deleted_and_the_day_after_kept(  # noqa: PLR0917
    business_app: Any, device: Device, home: Household, fake_clock: FakeClock,
    db: sqlite3.Connection, logs: Records,
) -> None:  # fmt: skip
    today = fake_clock.now().date()
    for days in (120, 92, 91, 1):
        seed_usage(db, device.agent, home.child_id, today - dt.timedelta(days=days))
    assert run(business_app)
    kept = {(today - dt.timedelta(days=d)).isoformat() for d in (91, 1)}
    assert usage_dates(db, device.device_id) == kept
    (entry,) = logs.runs()
    assert entry["details"]["deleted_usage"] == 2
    assert entry["count"] == 2


def test_usage_is_deleted_in_chunks_of_1000_per_transaction(
    business_app: Any, device: Device, home: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    first = fake_clock.now().date() - dt.timedelta(days=92 + 2300)
    db.executemany(
        "INSERT INTO device_daily_usage (device_id, local_date, child_id, used_sec, updated_at)"
        " VALUES (?, ?, ?, 600, '2026-01-01T00:00:00.000000Z')",
        [
            (device.device_id, (first + dt.timedelta(days=n)).isoformat(), home.child_id)
            for n in range(2300)
        ],
    )
    activity = business_app.state.container.business.activity
    real = activity.retention.ctx.delete_usage
    calls: list[tuple[int, int]] = []

    def spy(uow: Any, before: dt.date, limit: int) -> int:
        deleted: int = real(uow, before, limit)
        calls.append((limit, deleted))
        return deleted

    ctx = dataclasses.replace(activity.retention.ctx, delete_usage=spy)
    type(activity.retention)(ctx).run(CancelToken())
    assert calls == [(1000, 1000), (1000, 1000), (1000, 300)]
    assert usage_dates(db, device.device_id) == set()
