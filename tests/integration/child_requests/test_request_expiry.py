"""``expire_child_requests`` (task T210; FR-064a; research R-101, P-2; analysis H1, H2).

- it stores ``EXPIRED`` with ``decided_at = created_at + 30 d`` for requests pending 30 days or
  more and leaves younger ones (``30 d - 1 s`` kept; ``30 d`` and ``30 d + 1 s`` expired);
- it is idempotent; it works in chunks of 1 000 and stops between chunks on the cancel token;
- one log entry with actor ``SYSTEM``, origin ``job:expire_child_requests`` and the count; no
  audit record;
- reads show the same status before and after the job.
"""

from __future__ import annotations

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
from tests.acceptance.test_q15_requests import agent_with_view, get_request
from tests.api.child_requests.conftest import ISO, insert_request
from tests.api.devices.conftest import Household

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-064a", "FR-136")]

JOB = "expire_child_requests"
DAY_30 = dt.timedelta(days=30)
SECOND = dt.timedelta(seconds=1)


@pytest.fixture
def logs() -> Iterator[list[logging.LogRecord]]:
    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler, root = Keep(logging.DEBUG), logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield records
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def row(db: sqlite3.Connection, request_id: str) -> tuple[str, str | None]:
    query = "SELECT status, decided_at FROM child_requests WHERE id = ?"
    status, decided_at = db.execute(query, (request_id,)).fetchone()
    return str(status), decided_at


def audit_rows(db: sqlite3.Connection) -> int:
    return int(db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0])


def test_the_job_expires_requests_pending_30_days_or_more(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection,
    *, fake_clock: FakeClock, logs: list[logging.LogRecord],
) -> None:  # fmt: skip
    agent, _ = agent_with_view(bclient, home)
    now = fake_clock.now()
    ages = {"young": DAY_30 - SECOND, "exact": DAY_30, "old": DAY_30 + SECOND}
    made = {
        name: insert_request(
            db, child_id=home.child_id, device_id=agent.device_id, created_at=now - age
        )
        for name, age in ages.items()
    }
    decided = insert_request(db, child_id=home.child_id, device_id=agent.device_id,
                             created_at=now - 2 * DAY_30, status="REJECTED")  # fmt: skip
    before_reads = {k: get_request(bclient, home, v).json() for k, v in made.items()}
    records = audit_rows(db)
    assert business_app.state.container.jobs.run_once(JOB)
    assert row(db, made["young"]) == ("PENDING", None)
    for name in ("exact", "old"):
        assert row(db, made[name]) == ("EXPIRED", (now - ages[name] + DAY_30).strftime(ISO))
    assert row(db, decided)[0] == "REJECTED"
    after_reads = {k: get_request(bclient, home, v).json() for k, v in made.items()}
    assert after_reads == before_reads  # reads derived the same status before the job
    assert audit_rows(db) == records
    lines = [json.loads(JsonFormatter().format(r)) for r in logs if r.msg == "expiry run"]
    (line,) = [entry for entry in lines if entry.get("job") == JOB]
    assert line["details"]["actor"] == "SYSTEM"
    assert line["details"]["origin"] == f"job:{JOB}"
    assert line["details"]["expired_child_requests"] == 2
    assert line["count"] == 2


def test_a_second_run_changes_nothing(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection,
    *, fake_clock: FakeClock, logs: list[logging.LogRecord],
) -> None:  # fmt: skip
    agent, _ = agent_with_view(bclient, home)
    old = insert_request(db, child_id=home.child_id, device_id=agent.device_id,
                         created_at=fake_clock.now() - DAY_30)  # fmt: skip
    jobs = business_app.state.container.jobs
    assert jobs.run_once(JOB)
    first = row(db, old)
    logs.clear()
    assert jobs.run_once(JOB)
    assert row(db, old) == first == ("EXPIRED", fake_clock.now().strftime(ISO))
    assert [r for r in logs if r.msg == "expiry run" and getattr(r, "job", None) == JOB] == []


def test_the_job_works_in_chunks_and_stops_between_them_on_cancel(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection,
    *, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    from ogk.modules.child_requests.application import expiry  # noqa: PLC0415 - absent until T211

    assert expiry.CHUNK == 1000
    monkeypatch.setattr(expiry, "CHUNK", 2)
    agent, _ = agent_with_view(bclient, home)
    for n in range(5):
        insert_request(db, child_id=home.child_id, device_id=agent.device_id,
                       created_at=fake_clock.now() - DAY_30 - n * SECOND)  # fmt: skip
    checks: list[bool] = []

    class AfterOneChunk(CancelToken):
        @property
        def cancelled(self) -> bool:
            checks.append(True)
            return len(checks) > 1

    service = business_app.state.container.business.child_requests.expiry
    assert service.run(AfterOneChunk()) == 2
    expired = "SELECT count(*) FROM child_requests WHERE status = 'EXPIRED'"
    assert db.execute(expired).fetchone()[0] == 2
    assert service.run(CancelToken()) == 3
    assert db.execute(expired).fetchone()[0] == 5
