"""``retention_security``: security events older than a year are deleted (tasks T173, T175;
FR-125, SC-031; research R-84; data-model.md ``security_events.occurred_at``; PRIVACY.md).

Every 24 h, through the ``JobRunner`` lease, at most 1 000 rows per transaction, the token checked
before each chunk. A row is deleted when it is older than 365 days by the app clock AND by
SQLite's own clock (the window of the ``security_events_retention_only`` trigger), so a chunk
never aborts on the trigger whatever the app clock says. Rows are seeded relative to both clocks.
One log entry per run: actor ``SYSTEM``, origin ``job:retention_security``, run time and count,
never an id, a type or an address. Administrator audit records are not touched (FR-078's admin
part is deferred to User Story 12, R-84).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sqlite3
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from ogk import cli
from ogk.modules.audit.application import security_retention
from ogk.modules.audit.application.security_retention import RetainSecurityEvents
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.platform.jobs import CancelToken
from ogk.platform.logging import JsonFormatter
from tests.integration.audit.test_audit_verify_cli import environment

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-125", "SC-031")]

__all__ = ["environment"]

JOB = "retention_security"
ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


def add(db: sqlite3.Connection, occurred_at: dt.datetime, count: int = 1) -> list[str]:
    stamp = occurred_at.astimezone(dt.UTC).strftime(ISO)
    ids = [str(uuid.uuid4()) for _ in range(count)]
    db.executemany(
        "INSERT INTO security_events (id, type, user_id, device_id, occurred_at, source_ip_enc,"
        " reason_code, created_at) VALUES (?, 'LOGIN_FAILED', NULL, NULL, ?, NULL, NULL, ?)",
        [(event_id, stamp, stamp) for event_id in ids],
    )
    db.commit()
    return ids


def remaining(db: sqlite3.Connection) -> set[str]:
    return {str(r[0]) for r in db.execute("SELECT id FROM security_events")}


def clocks(fake_clock: FakeClock) -> tuple[dt.datetime, dt.datetime]:
    """(the earlier, the later) of the real time (SQLite's ``now``) and the app clock."""
    real = dt.datetime.now(dt.UTC)
    return min(real, fake_clock.now()), max(real, fake_clock.now())


def retention(app: Any) -> Any:
    return app.state.container.business.security_retention


class Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def runs(self) -> list[dict[str, Any]]:
        lines = [JsonFormatter().format(r) for r in self.records if r.msg == "retention run"]
        return [line for line in map(json.loads, lines) if line.get("job") == JOB]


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


def test_the_job_runs_every_24_hours_in_chunks_of_1000() -> None:
    assert security_retention.JOB_NAME == JOB
    assert security_retention.INTERVAL_SECONDS == 24 * 60 * 60
    assert security_retention.CHUNK == 1000


def test_events_older_than_a_year_are_deleted_and_younger_ones_kept(
    business_app: Any, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    earlier, later = clocks(fake_clock)
    (old,) = add(db, earlier - dt.timedelta(days=366))
    (young,) = add(db, later - dt.timedelta(days=364))
    assert business_app.state.container.jobs.run_once(JOB)
    assert remaining(db) == {young}
    assert old not in remaining(db)


def test_an_app_clock_ahead_of_sqlite_never_trips_the_trigger(
    business_app: Any, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    real = dt.datetime.now(dt.UTC)
    fake_clock.set(real + dt.timedelta(days=1))  # the app believes it is a day later
    (old,) = add(db, real - dt.timedelta(days=367))
    # older than a year by the app clock, not yet by SQLite's: inside the trigger's window
    (inside,) = add(db, real - dt.timedelta(days=365) + dt.timedelta(hours=12))
    retention(business_app).run(CancelToken())  # no chunk aborts
    assert remaining(db) == {inside}
    assert old not in remaining(db)


def test_rows_are_deleted_in_chunks_and_a_cancelled_token_stops_between_them(
    business_app: Any, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    earlier, _ = clocks(fake_clock)
    add(db, earlier - dt.timedelta(days=400), count=2500)
    job = retention(business_app)
    real = job.store_factory
    chunks: list[int] = []
    token = CancelToken()

    def spied(uow: Any, cipher: Any) -> Any:
        store = real(uow, cipher)

        class Spy:
            def delete_security_events_before(self, cutoff: dt.datetime, limit: int) -> int:
                deleted: int = store.delete_security_events_before(cutoff, limit)
                chunks.append(deleted)
                token.cancel()  # stop() arrives during the first chunk
                return deleted

        return Spy()

    RetainSecurityEvents(job.uow, job.clock, job.cipher, spied).run(token)
    assert chunks == [1000]  # the second chunk never starts
    assert len(remaining(db)) == 1500

    chunks.clear()
    RetainSecurityEvents(job.uow, job.clock, job.cipher, spied).run(CancelToken())
    assert chunks[0] == 1000


def test_one_log_entry_per_run_with_counts_only(
    business_app: Any, db: sqlite3.Connection, fake_clock: FakeClock, logs: Records
) -> None:
    earlier, _ = clocks(fake_clock)
    ids = add(db, earlier - dt.timedelta(days=400), count=3)
    assert business_app.state.container.jobs.run_once(JOB)

    (entry,) = logs.runs()
    assert entry["count"] == 3
    details = entry["details"]
    assert (details["actor"], details["origin"]) == ("SYSTEM", f"job:{JOB}")
    assert details["deleted_security_events"] == 3
    assert dt.datetime.fromisoformat(details["run_at"]) == fake_clock.now()
    text = json.dumps(entry)
    assert not any(event_id in text for event_id in ids)
    assert "LOGIN_FAILED" not in text
    assert "source_ip" not in text


# ----------------------------------------------------------------------------- regression
def test_administrator_audit_records_stay_untouched_by_every_job(
    business_app: Any, home: Any, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    """FR-078's admin part is deferred to User Story 12 (R-84): no job deletes these yet."""
    before = db.execute("SELECT count(*) FROM admin_audit_records").fetchone()[0]
    assert before > 0  # the provisioning of the household's parent
    fake_clock.advance(days=400)
    jobs = business_app.state.container.jobs
    for name in jobs.names:
        assert jobs.run_once(name), name
    assert db.execute("SELECT count(*) FROM admin_audit_records").fetchone()[0] == before


def test_the_maintenance_command_runs_the_job(
    environment: Settings,
    business_app: Any,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``ogk maintenance run retention_security`` (gate (d); the deploy plan's manual check)."""
    real = dt.datetime.now(dt.UTC)
    (old,) = add(db, real - dt.timedelta(days=400))  # the CLI runs on the system clock
    status = cli.cmd_maintenance_run(argparse.Namespace(job=JOB))
    output = capsys.readouterr().out
    assert (status, output.strip()) == (0, "completed")
    assert old not in remaining(db)
