"""``privacy_deletions``: the server side of an activity-data deletion (tasks T411, T412;
FR-079, FR-080, FR-128; research R-89).

For each ``IN_PROGRESS`` request, oldest first: the child's events in the tombstone's range are
deleted (their sync records kept with ``activity_event_id`` NULL, so a re-upload stays
``DUPLICATE``) and the usage rows of the range's past local dates, 1 000 rows per transaction
with the cancel token checked before each chunk; then the request is ``COMPLETED`` with
``server_completed_at``. A stopped run leaves the request ``IN_PROGRESS`` and the next run
finishes it. A run that changed anything writes one log entry (actor ``SYSTEM``, origin
``job:privacy_deletions``, counts only). Other children's and households' rows are untouched.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import logging
import sqlite3
from collections.abc import Iterator
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk import cli
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.platform.jobs import CancelToken
from ogk.platform.logging import JsonFormatter
from tests.acceptance.test_q05_q07_policies import heartbeat
from tests.api.devices.conftest import Household
from tests.api.privacy.conftest import read_deletion, request_deletion
from tests.integration.activity.conftest import Device, entries, ingest, new_device, outcomes
from tests.integration.audit.test_audit_verify_cli import environment

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-079", "FR-080", "FR-128")]

__all__ = ["environment"]

JOB = "privacy_deletions"
TZ = ZoneInfo("Europe/Berlin")  # the child's time zone (tests._support.accounts.create_child)
SUBJECT = "zqdeletedsubject.exe"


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
        lines = [JsonFormatter().format(r) for r in self.records if r.msg == "privacy deletion run"]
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


def stamp(instant: dt.datetime) -> str:
    return instant.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def api_stamp(instant: dt.datetime) -> str:
    return instant.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def run(app: Any) -> bool:
    ran: bool = app.state.container.jobs.run_once(JOB)
    return ran


def events_of(db: sqlite3.Connection, child_id: str) -> list[str]:
    query = "SELECT ts FROM activity_events WHERE child_id = ? ORDER BY ts"
    return [r[0][:19] for r in db.execute(query, (child_id,))]


def sync_records(db: sqlite3.Connection, device_id: str) -> list[tuple[str, int | None]]:
    query = (
        "SELECT event_ts, activity_event_id FROM event_sync_records WHERE device_id = ?"
        " ORDER BY event_ts"
    )
    return [(r[0][:19], r[1]) for r in db.execute(query, (device_id,))]


def usage_dates(db: sqlite3.Connection, device_id: str) -> list[str]:
    query = "SELECT local_date FROM device_daily_usage WHERE device_id = ? ORDER BY local_date"
    return [r[0] for r in db.execute(query, (device_id,))]


def seed_usage(db: sqlite3.Connection, device: Device, day: dt.date) -> None:
    db.execute(
        "INSERT INTO device_daily_usage (device_id, local_date, child_id, used_sec, updated_at)"
        " VALUES (?, ?, ?, 600, '2026-01-01T00:00:00.000000Z')",
        (device.device_id, day.isoformat(), str(device.uploader.child_id)),
    )


def status(db: sqlite3.Connection, deletion_id: str) -> tuple[str, str | None]:
    row = db.execute(
        "SELECT server_status, server_completed_at FROM data_deletion_requests WHERE id = ?",
        (deletion_id,),
    ).fetchone()
    return row[0], row[1]


def accepted(client: TestClient, household: Household, body: dict[str, Any] | None = None) -> str:
    response = request_deletion(client, household.session, household.child_id, body)
    assert response.status_code == 202, response.text
    deletion_id: str = response.json()["id"]
    return deletion_id


def today(clock: FakeClock) -> dt.date:
    return clock.now().astimezone(TZ).date()


# ----------------------------------------------------------------------------- events
def test_events_in_the_range_go_and_their_sync_records_stay_for_duplicates(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    now = fake_clock.now()
    before, inside, after = (now - dt.timedelta(days=d) for d in (5, 3, 1))
    items = entries(*(device.event(fake_clock, ts=stamp(t)) for t in (before, inside, after)))
    ingest(business_app, device, items)
    body = {
        "range_start": api_stamp(now - dt.timedelta(days=4)),
        "range_end": api_stamp(now - dt.timedelta(days=2)),
    }
    accepted(bclient, home, body)
    assert run(business_app)
    assert events_of(db, home.child_id) == [stamp(before)[:19], stamp(after)[:19]]
    records = dict(sync_records(db, device.device_id))
    assert len(records) == 3
    assert records[stamp(inside)[:19]] is None  # kept, pointing at nothing
    assert all(v is not None for k, v in records.items() if k != stamp(inside)[:19])
    replay = ingest(business_app, device, [items[1]])
    assert outcomes(replay) == [("DUPLICATE", None)]
    assert len(events_of(db, home.child_id)) == 2


def test_all_data_deletes_every_event_up_to_the_request(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    ingest(
        business_app,
        device,
        entries(
            device.event(fake_clock, ts=stamp(fake_clock.now() - dt.timedelta(days=60))),
            device.event(fake_clock),
        ),
    )
    accepted(bclient, home)
    assert run(business_app)
    assert events_of(db, home.child_id) == []


# ----------------------------------------------------------------------------- usage
def test_usage_of_the_covered_past_dates_goes_and_today_stays(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    day = today(fake_clock)
    for back in (6, 4, 2, 1):
        seed_usage(db, device, day - dt.timedelta(days=back))
    assert heartbeat(bclient, device.agent, fake_clock, used_sec=900).status_code == 200
    start = dt.datetime.combine(day - dt.timedelta(days=4), dt.time(12), TZ)
    accepted(bclient, home, {"range_start": api_stamp(start)})  # up to now
    assert run(business_app)
    assert usage_dates(db, device.device_id) == [
        (day - dt.timedelta(days=6)).isoformat(),  # before the start's local date
        day.isoformat(),  # the deletion day: kept while it is today (R-90)
    ]


def test_a_range_that_ended_on_a_past_day_deletes_that_day_too(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    day = today(fake_clock)
    for back in (3, 2, 1):
        seed_usage(db, device, day - dt.timedelta(days=back))
    end = dt.datetime.combine(day - dt.timedelta(days=2), dt.time(10), TZ)
    accepted(bclient, home, {"range_end": api_stamp(end)})
    assert run(business_app)
    assert usage_dates(db, device.device_id) == [(day - dt.timedelta(days=1)).isoformat()]


# ----------------------------------------------------------------------------- completion
def test_the_request_is_completed_with_its_time(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    deletion_id = accepted(bclient, home)
    fake_clock.advance(seconds=30)
    assert run(business_app)
    server_status, completed_at = status(db, deletion_id)
    assert server_status == "COMPLETED"
    assert completed_at is not None
    assert dt.datetime.fromisoformat(completed_at) == fake_clock.now()
    body = read_deletion(bclient, home.session, deletion_id).json()
    assert (body["server_status"], body["server_completed_at"]) == (
        "COMPLETED",
        api_stamp(fake_clock.now()),
    )
    assert run(business_app)  # nothing left: a second run changes nothing
    assert status(db, deletion_id) == (server_status, completed_at)


def test_requests_are_processed_oldest_first(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    first = accepted(bclient, home)
    fake_clock.advance(seconds=1)
    second = accepted(bclient, home)
    privacy = business_app.state.container.business.privacy
    order: list[str] = []
    real = privacy.ctx.deletions

    class Spy:
        def __init__(self, uow: Any) -> None:
            self._repo = real(uow)

        def __getattr__(self, name: str) -> Any:
            method = getattr(self._repo, name)
            if name != "complete":
                return method

            def complete(deletion_id: Any, now: dt.datetime) -> bool:
                order.append(str(deletion_id))
                done: bool = method(deletion_id, now)
                return done

            return complete

    job = type(privacy.server_deletion)(dataclasses.replace(privacy.ctx, deletions=Spy))
    job.run(CancelToken())
    assert order == [first, second]
    assert status(db, first)[0] == status(db, second)[0] == "COMPLETED"


def test_rows_are_deleted_in_chunks_of_1000_per_transaction(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    for _ in range(5):
        ingest(business_app, device, entries(*(device.event(fake_clock) for _ in range(460))))
    accepted(bclient, home)
    privacy = business_app.state.container.business.privacy
    real = privacy.ctx.activity_eraser
    calls: list[tuple[int, int]] = []

    class Spy:
        def delete_events(self, uow: Any, child_id: Any, start: Any, end: Any, limit: int) -> int:
            deleted: int = real.delete_events(uow, child_id, start, end, limit)
            calls.append((limit, deleted))
            return deleted

    job = type(privacy.server_deletion)(dataclasses.replace(privacy.ctx, activity_eraser=Spy()))
    job.run(CancelToken())
    assert calls == [(1000, 1000), (1000, 1000), (1000, 300)]
    assert events_of(db, home.child_id) == []


def test_a_stopped_run_leaves_the_request_in_progress_and_the_next_run_finishes(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    for _ in range(5):
        ingest(business_app, device, entries(*(device.event(fake_clock) for _ in range(460))))
    deletion_id = accepted(bclient, home)
    privacy = business_app.state.container.business.privacy
    real = privacy.ctx.activity_eraser
    token = CancelToken()

    class StopAfterOneChunk:
        def delete_events(self, uow: Any, child_id: Any, start: Any, end: Any, limit: int) -> int:
            deleted: int = real.delete_events(uow, child_id, start, end, limit)
            token.cancel()  # the service is stopping: checked before the next chunk
            return deleted

    job = type(privacy.server_deletion)(
        dataclasses.replace(privacy.ctx, activity_eraser=StopAfterOneChunk())
    )
    job.run(token)
    assert len(events_of(db, home.child_id)) == 1300
    assert status(db, deletion_id)[0] == "IN_PROGRESS"
    assert run(business_app)  # the next run (or a restart) finishes the work
    assert events_of(db, home.child_id) == []
    assert status(db, deletion_id)[0] == "COMPLETED"


def test_a_cancelled_token_deletes_nothing(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    ingest(business_app, device, entries(device.event(fake_clock)))
    deletion_id = accepted(bclient, home)
    token = CancelToken()
    token.cancel()
    business_app.state.container.business.privacy.server_deletion.run(token)
    assert len(events_of(db, home.child_id)) == 1
    assert status(db, deletion_id)[0] == "IN_PROGRESS"


def test_a_request_made_while_the_job_runs_is_taken_by_the_next_run(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    jobs = business_app.state.container.jobs
    assert jobs.try_acquire(JOB)  # a run is in progress
    ingest(business_app, device, entries(device.event(fake_clock)))
    deletion_id = accepted(bclient, home)  # its kick cannot run now
    assert run(business_app) is False
    jobs.release(JOB)
    assert run(business_app)
    assert status(db, deletion_id)[0] == "COMPLETED"
    assert events_of(db, home.child_id) == []


def test_the_kick_runs_the_job_once_the_scheduler_is_running(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    privacy = business_app.state.container.business.privacy
    kicked: list[str] = []
    jobs = business_app.state.container.jobs
    real_run_once = jobs.run_once

    def run_once(name: str) -> bool:
        kicked.append(name)
        ran: bool = real_run_once(name)
        return ran

    jobs.run_once = run_once  # type: ignore[method-assign]
    try:
        accepted(bclient, home)  # the scheduler is not running in tests: no kick
        assert kicked == []
        privacy.ctx.kick.run_now()  # what a kick does once it is
        assert kicked == [JOB]
    finally:
        del jobs.run_once
    assert db.execute("SELECT server_status FROM data_deletion_requests").fetchone() == (
        "COMPLETED",
    )


# ----------------------------------------------------------------------------- log entry
def test_a_run_that_changed_anything_writes_one_log_entry_with_counts_only(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    logs: Records,
) -> None:
    ingest(business_app, device, entries(device.event(fake_clock, subject=SUBJECT)))
    seed_usage(db, device, today(fake_clock) - dt.timedelta(days=1))
    accepted(bclient, home)
    assert run(business_app)
    assert run(business_app)  # nothing to do: no entry
    (entry,) = logs.runs()
    assert entry["job"] == JOB
    assert entry["details"] == {
        "actor": "SYSTEM",
        "origin": "job:privacy_deletions",
        "run_at": fake_clock.now().isoformat(),
        "completed_requests": 1,
        "deleted_events": 1,
        "deleted_usage": 1,
    }
    text = json.dumps(entry)
    assert SUBJECT not in text
    assert home.child_id not in text
    assert not any(word in text.lower() for word in ("address", "client_ip", "remote"))


# ----------------------------------------------------------------------------- isolation
def test_other_childrens_and_households_rows_are_untouched(  # noqa: PLR0917
    business_app: Any,
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    other = new_device(bclient, neighbour)
    ingest(business_app, device, entries(device.event(fake_clock)))
    ingest(business_app, other, entries(other.event(fake_clock)))
    yesterday = today(fake_clock) - dt.timedelta(days=1)
    seed_usage(db, device, yesterday)
    seed_usage(db, other, yesterday)
    accepted(bclient, home)
    assert run(business_app)
    assert events_of(db, home.child_id) == []
    assert usage_dates(db, device.device_id) == []
    assert len(events_of(db, neighbour.child_id)) == 1
    assert usage_dates(db, other.device_id) == [yesterday.isoformat()]


# ----------------------------------------------------------------------------- CLI
def test_ogk_maintenance_run_privacy_deletions_works(
    environment: Settings,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    capsys: pytest.CaptureFixture[str],
) -> None:
    deletion_id = accepted(bclient, home)
    status_code = cli.cmd_maintenance_run(argparse.Namespace(job=JOB))
    assert status_code == 0
    assert "completed" in capsys.readouterr().out
    assert status(db, deletion_id)[0] == "COMPLETED"
