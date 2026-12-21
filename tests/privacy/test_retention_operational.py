"""``retention_operational`` for commands: terminal commands older than 90 days are deleted
(tasks T160, T167; FR-078; research R-78, R-67; PRIVACY.md).

Every 24 h, through the ``JobRunner`` lease, commands with ``completed_at < now - 90 d`` are
deleted, at most 1 000 rows per transaction; open commands have no ``completed_at`` and are kept.
A run writes one structured log entry (actor ``SYSTEM``, origin ``job:retention_operational``,
run time, count), never a device, command or address, and no audit record. The device purge's
part (the commands ``DeviceDataEraser``) is tests/integration/devices/test_purge_commands.py.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
import sqlite3
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.commands.application import retention
from ogk.platform.clock import FakeClock
from ogk.platform.jobs import CancelToken
from ogk.platform.logging import JsonFormatter
from tests.api.devices.conftest import EnrolledDevice, Household, enroll_new

pytestmark = [pytest.mark.privacy, pytest.mark.req("FR-078", "FR-137", "SC-039")]

JOB = "retention_operational"
ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home, fingerprint=f"fp-{uuid.uuid4().hex}")


class Seq:
    def __init__(self) -> None:
        self.value = 0

    def next(self) -> int:
        self.value += 1
        return self.value


@pytest.fixture
def seq() -> Seq:
    return Seq()


def add(
    db: sqlite3.Connection,
    device: EnrolledDevice,
    seq: Seq,
    *,
    ended_days_ago: float | None,
    clock: FakeClock,
    count: int = 1,
) -> list[str]:
    """Commands of the device: terminal ``ended_days_ago`` days ago, or open (``None``)."""
    parent_id = db.execute(
        "SELECT parent_id FROM devices WHERE id = ?", (device.device_id,)
    ).fetchone()[0]
    ids = []
    for _ in range(count):
        if ended_days_ago is None:
            created = clock.now()
            status, origin, completed = "PENDING", None, None
        else:
            ended = clock.now() - dt.timedelta(days=ended_days_ago)
            created = ended - dt.timedelta(minutes=10)
            status, origin, completed = "EXPIRED", "EXPIRY", ended.strftime(ISO)
        command_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO remote_commands (id, parent_id, device_id, type, grant_minutes, seq,"
            " status, origin, created_at, expires_at, completed_at, closed_origin)"
            " VALUES (?, ?, ?, 'LOCK', NULL, ?, ?, 'PARENT', ?, ?, ?, ?)",
            (
                command_id,
                parent_id,
                device.device_id,
                seq.next(),
                status,
                created.strftime(ISO),
                (created + dt.timedelta(minutes=10)).strftime(ISO),
                completed,
                origin,
            ),
        )
        ids.append(command_id)
    db.commit()
    return ids


def remaining(db: sqlite3.Connection) -> set[str]:
    return {row[0] for row in db.execute("SELECT id FROM remote_commands")}


def run(app: Any) -> bool:
    ran: bool = app.state.container.jobs.run_once(JOB)
    return ran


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


def test_the_job_runs_every_24_hours() -> None:
    assert retention.JOB_NAME == JOB
    assert retention.INTERVAL_SECONDS == 24 * 60 * 60
    assert retention.CHUNK == 1000


def test_terminal_commands_older_than_90_days_are_deleted_and_the_rest_kept(
    business_app: Any,
    device: EnrolledDevice,
    seq: Seq,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    (old,) = add(db, device, seq, ended_days_ago=91, clock=fake_clock)
    (boundary,) = add(db, device, seq, ended_days_ago=90, clock=fake_clock)  # strictly older
    (recent,) = add(db, device, seq, ended_days_ago=1, clock=fake_clock)
    (still_open,) = add(db, device, seq, ended_days_ago=None, clock=fake_clock)
    assert run(business_app)
    assert remaining(db) == {boundary, recent, still_open}
    assert old not in remaining(db)


def test_rows_are_deleted_in_chunks_of_1000_per_transaction(
    business_app: Any,
    device: EnrolledDevice,
    seq: Seq,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    add(db, device, seq, ended_days_ago=100, clock=fake_clock, count=2300)
    commands = business_app.state.container.business.commands
    retention = commands.retention
    real = retention.ctx.commands
    calls: list[list[tuple[int, int]]] = []

    class Spy:
        def __init__(self, uow: Any) -> None:
            self._store = real(uow)
            self.calls: list[tuple[int, int]] = []
            calls.append(self.calls)

        def delete_completed_before(self, cutoff: dt.datetime, limit: int) -> int:
            deleted: int = self._store.delete_completed_before(cutoff, limit)
            self.calls.append((limit, deleted))
            return deleted

    spied = type(retention)(dataclasses.replace(retention.ctx, commands=Spy))
    spied.run(CancelToken())
    used = [c for c in calls if c]
    assert all(len(c) == 1 for c in used), "one chunk per transaction"
    assert [c[0] for c in used] == [(1000, 1000), (1000, 1000), (1000, 300)]
    assert remaining(db) == set()


def test_the_lease_prevents_an_overlapping_run(
    business_app: Any,
    device: EnrolledDevice,
    seq: Seq,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    add(db, device, seq, ended_days_ago=91, clock=fake_clock)
    jobs = business_app.state.container.jobs
    assert jobs.try_acquire(JOB)  # another run holds the lease
    assert run(business_app) is False
    assert len(remaining(db)) == 1
    jobs.release(JOB)
    assert run(business_app)
    assert remaining(db) == set()


def test_each_run_writes_one_log_entry_without_device_or_command(  # noqa: PLR0917 - fixtures
    business_app: Any,
    device: EnrolledDevice,
    seq: Seq,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    logs: Records,
) -> None:
    ids = add(db, device, seq, ended_days_ago=95, clock=fake_clock, count=2)
    add(db, device, seq, ended_days_ago=3, clock=fake_clock)
    assert run(business_app)
    assert run(business_app)
    first, second = logs.runs()
    assert first["details"] == {
        "actor": "SYSTEM",
        "origin": "job:retention_operational",
        "run_at": fake_clock.now().isoformat(),
        "deleted_commands": 2,
        "deleted_child_requests": 0,  # US10 (approved numeric log key)
    }
    assert first["count"] == 2
    assert second["details"]["deleted_commands"] == 0
    for line in (first, second):
        text = json.dumps(line)
        assert device.device_id not in text
        assert not any(command_id in text for command_id in ids)
        assert not any(word in text.lower() for word in ("address", "client_ip", "remote"))


def test_no_audit_record_is_written(
    business_app: Any,
    device: EnrolledDevice,
    seq: Seq,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    add(db, device, seq, ended_days_ago=91, clock=fake_clock)

    def counts() -> tuple[int, ...]:
        tables = (
            "policy_audit_records",
            "household_audit_records",
            "admin_audit_records",
            "security_events",
        )
        return tuple(db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables)  # noqa: S608

    before = counts()
    assert run(business_app)
    assert counts() == before
    assert remaining(db) == set()


# ----------------------------------------------------------------------------- child requests
# US10 (task T438; FR-136; research R-101): resolved requests whose decided_at is more than 90
# days ago are deleted by the same job, through the commands-owned OperationalRetentionStep.
def request(
    db: sqlite3.Connection, home: Household, device: EnrolledDevice, clock: FakeClock, *,
    status: str, decided_days_ago: float | None, kind: str = "ADDITIONAL_TIME",
    executable: str | None = None,
) -> str:  # fmt: skip
    """A request of the device: decided ``decided_days_ago`` days ago, or pending (``None``).

    ``kind`` and ``executable`` let a caller store a ``BLOCKED_APP`` row (Contract Pack v1.10.0;
    the 0011 CHECK requires ``executable`` exactly for that type).
    """
    parent_id = db.execute("SELECT parent_id FROM children WHERE id = ?", (home.child_id,))
    decided = (
        None if decided_days_ago is None
        else clock.now() - dt.timedelta(days=decided_days_ago)
    )  # fmt: skip
    created = (decided or clock.now()) - dt.timedelta(days=1)
    request_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO child_requests (id, parent_id, child_id, device_id, type, executable, status,"
        " created_at, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (request_id, parent_id.fetchone()[0], home.child_id, device.device_id, kind, executable,
         status, created.strftime(ISO), None if decided is None else decided.strftime(ISO)),
    )  # fmt: skip
    db.commit()
    return request_id


def requests_left(db: sqlite3.Connection) -> set[str]:
    return {row[0] for row in db.execute("SELECT id FROM child_requests")}


def test_resolved_requests_older_than_90_days_are_deleted_and_the_rest_kept(
    business_app: Any, home: Household, device: EnrolledDevice, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    old = {
        request(db, home, device, fake_clock, status=status, decided_days_ago=90.01)
        for status in ("APPROVED", "REJECTED", "EXPIRED")
    }
    kept = {
        request(db, home, device, fake_clock, status="REJECTED", decided_days_ago=89.99),
        request(db, home, device, fake_clock, status="PENDING", decided_days_ago=None),
    }
    assert run(business_app)
    assert requests_left(db) == kept
    assert old.isdisjoint(requests_left(db))


@pytest.mark.req("FR-063", "FR-136")
def test_a_resolved_blocked_app_request_is_deleted_with_the_rest(
    business_app: Any, home: Household, device: EnrolledDevice, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    """A ``BLOCKED_APP`` row (with its ``executable``) is subject to the same 90-day rule as every
    other request type (Contract Pack v1.10.0): deleted when old, kept while recent."""
    old = request(db, home, device, fake_clock, status="REJECTED", decided_days_ago=90.01,
                  kind="BLOCKED_APP", executable="scratch.exe")  # fmt: skip
    kept = request(db, home, device, fake_clock, status="REJECTED", decided_days_ago=89.99,
                   kind="BLOCKED_APP", executable="minecraft.exe")  # fmt: skip
    assert run(business_app)
    assert requests_left(db) == {kept}
    assert old not in requests_left(db)


def test_requests_are_deleted_in_chunks(
    business_app: Any, home: Household, device: EnrolledDevice, fake_clock: FakeClock,
    *, db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.setattr(retention, "CHUNK", 2)
    for _ in range(5):
        request(db, home, device, fake_clock, status="REJECTED", decided_days_ago=95)
    result = business_app.state.container.business.commands.retention.run(CancelToken())
    assert result.deleted_child_requests == 5
    assert requests_left(db) == set()


def test_a_deleted_request_leaves_its_grant_with_no_link(
    business_app: Any, home: Household, device: EnrolledDevice, seq: Seq,
    *, fake_clock: FakeClock, db: sqlite3.Connection,
) -> None:  # fmt: skip
    request_id = request(db, home, device, fake_clock, status="APPROVED", decided_days_ago=95)
    (grant,) = add(db, device, seq, ended_days_ago=3, clock=fake_clock)  # a recent command
    db.execute(
        "UPDATE remote_commands SET type = 'GRANT_EXTRA_TIME', grant_minutes = 15,"
        " origin = 'CHILD_REQUEST', child_request_id = ? WHERE id = ?",
        (request_id, grant),
    )
    db.commit()
    assert run(business_app)
    assert requests_left(db) == set()
    link = "SELECT child_request_id FROM remote_commands WHERE id = ?"
    assert db.execute(link, (grant,)).fetchone()[0] is None


def test_the_log_entry_counts_the_deleted_requests(
    business_app: Any, home: Household, device: EnrolledDevice, fake_clock: FakeClock,
    *, db: sqlite3.Connection, logs: Records,
) -> None:  # fmt: skip
    request_id = request(db, home, device, fake_clock, status="EXPIRED", decided_days_ago=95)
    assert run(business_app)
    (line,) = logs.runs()
    assert line["details"]["deleted_child_requests"] == 1
    assert line["details"]["deleted_commands"] == 0
    assert request_id not in json.dumps(line)
