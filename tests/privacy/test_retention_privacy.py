"""``retention_privacy``: tombstones, deletion requests and journal lines follow their retention
(task T180; FR-078, FR-129; research R-93, R-95). Daily, under its lease (the R-84 pattern).

- A tombstone goes once its ``range_end`` is more than 90 days old, never with its request (the
  request's own retention is longer when its range ended before it was made).
- A request (its instructions cascade) goes 90 days after it is ``COMPLETED`` and its last
  instruction closed; never while an instruction is open.
- Journal lines older than 30 days are pruned (``pruned_through`` rises).
- A deleted child's row is still purged after its ``CHILD`` request's retention (the purge needs
  no unfinished request; R-92, R-95).
- One log entry per run: actor ``SYSTEM``, origin ``job:retention_privacy``, run time, counts; no
  identifier, no address.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.privacy.infrastructure.journal import DeletionJournal
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from tests.acceptance.test_q05_q07_policies import heartbeat
from tests.acceptance.test_q13_q19_privacy import (
    accepted,
    confirm,
    instructions_of,
    ready,
)
from tests.api.devices.conftest import Household
from tests.integration.activity.conftest import stamp
from tests.integration.privacy.test_child_deletion import deleted, kid, run_job
from tests.integration.privacy.test_child_jobs import Records, logs

__all__ = ["kid", "logs"]

pytestmark = [pytest.mark.privacy, pytest.mark.req("FR-078", "FR-129")]

JOB = "retention_privacy"


def run(app: Any, job: str = JOB) -> None:
    assert app.state.container.jobs.run_once(job)


def count(db: sqlite3.Connection, sql: str, *args: Any) -> int:
    return int(db.execute(sql, args).fetchone()[0])


def tombstones(db: sqlite3.Connection) -> int:
    return count(db, "SELECT count(*) FROM deletion_tombstones")


def requests(db: sqlite3.Connection) -> int:
    return count(db, "SELECT count(*) FROM data_deletion_requests")


def exists(db: sqlite3.Connection, request_id: str) -> bool:
    """The parent's session expires long before these retentions: read the database."""
    return bool(count(db, "SELECT count(*) FROM data_deletion_requests WHERE id = ?", request_id))


def old_range(clock: FakeClock, days: int) -> dict[str, str]:
    """A range that ended ``days`` before now."""
    end = clock.now() - dt.timedelta(days=days)
    return {"range_start": stamp(end - dt.timedelta(days=1)), "range_end": stamp(end)}


def test_a_tombstone_goes_90_days_after_its_range_end_and_never_with_its_request(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    done = accepted(bclient, home, body=old_range(fake_clock, 60))  # no device: no instruction
    run(business_app, "privacy_deletions")
    fake_clock.advance(days=29)
    run(business_app)
    assert tombstones(db) == 1  # range_end 89 days ago: kept
    fake_clock.advance(days=1, seconds=1)
    run(business_app)
    assert tombstones(db) == 0
    assert exists(db, done["id"])  # the request stays
    fake_clock.advance(days=60)
    run(business_app)
    assert not exists(db, done["id"])


def test_a_request_goes_90_days_after_its_last_instruction_closed_and_not_while_one_is_open(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    agent, _ = ready(bclient, home)
    kept = accepted(bclient, home)
    gone = accepted(bclient, home)
    run(business_app, "privacy_deletions")
    found = instructions_of(heartbeat(bclient, agent, fake_clock))
    (instruction,) = [i for i in found if i["deletion_request_id"] == gone["id"]]
    assert confirm(bclient, agent, instruction["instruction_id"], fake_clock).status_code == 200
    fake_clock.advance(days=89)
    run(business_app)
    assert requests(db) == 2  # 89 days after completion: both kept
    fake_clock.advance(days=1, seconds=1)
    run(business_app)
    assert not exists(db, gone["id"])
    assert exists(db, kept["id"])  # its instruction is open
    rows = "SELECT count(*) FROM device_deletion_instructions WHERE deletion_request_id = ?"
    assert count(db, rows, gone["id"]) == 0  # the instructions cascade
    assert count(db, rows, kept["id"]) == 1


def test_journal_lines_older_than_30_days_are_pruned(  # noqa: PLR0917
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock,
    settings: Settings, db: sqlite3.Connection,
) -> None:  # fmt: skip
    accepted(bclient, home)
    fake_clock.advance(seconds=60)
    accepted(bclient, home)
    fake_clock.advance(days=30, seconds=1 - 60)  # the first line is 30 days and a second old
    run(business_app)
    contents = DeletionJournal(settings.data_dir).read()
    assert [e.seq for e in contents.entries] == [2]
    assert contents.pruned_through == 1
    assert requests(db) == 2  # the requests keep their own retention
    assert count(db, "SELECT applied_seq FROM deletion_journal_state") == 2


def test_a_deleted_child_is_still_purged_after_its_request_is_gone(
    business_app: Any, bclient: TestClient, kid: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    agent, _ = ready(bclient, kid)
    request = deleted(bclient, kid)
    run_job(business_app)
    fake_clock.advance(days=31)
    run(business_app, "revoke_deleted_child_devices")  # its instruction closes UNCONFIRMABLE
    fake_clock.advance(days=91)
    run(business_app)
    assert count(db, "SELECT count(*) FROM data_deletion_requests WHERE id = ?", request["id"]) == 0
    # As purge_removed_devices does 90 days after revocation.
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("DELETE FROM device_credentials WHERE device_id = ?", (agent.device_id,))
    db.execute("DELETE FROM devices WHERE id = ?", (agent.device_id,))
    run(business_app, "purge_deleted_children")
    assert count(db, "SELECT count(*) FROM children WHERE id = ?", kid.child_id) == 0


def test_the_lease_prevents_an_overlapping_run(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    accepted(bclient, home)
    run(business_app, "privacy_deletions")
    fake_clock.advance(days=91)
    jobs = business_app.state.container.jobs
    assert jobs.try_acquire(JOB)  # another run holds the lease
    assert jobs.run_once(JOB) is False
    assert requests(db) == 1
    jobs.release(JOB)
    run(business_app)
    assert requests(db) == 0


def test_each_run_writes_one_log_entry_with_counts_only(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock,
    logs: Records,
) -> None:  # fmt: skip
    done = accepted(bclient, home)
    run(business_app, "privacy_deletions")
    fake_clock.advance(days=91)
    run(business_app)
    run(business_app)
    first, second = logs.runs(JOB)
    assert first["details"] == {
        "actor": "SYSTEM",
        "origin": f"job:{JOB}",
        "run_at": fake_clock.now().isoformat(),
        "deleted_tombstones": 1,
        "deleted_requests": 1,
        "pruned_journal_entries": 1,
    }
    assert first["count"] == 3
    assert second["count"] == 0
    for entry in (first, second):
        text = json.dumps(entry)
        assert done["id"] not in text
        assert home.child_id not in text
        assert not any(word in text.lower() for word in ("address", "client_ip", "remote"))
