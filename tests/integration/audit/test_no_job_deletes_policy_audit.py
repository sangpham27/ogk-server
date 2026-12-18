"""No background job deletes a policy audit record (tasks T396, T175; FR-125, SC-031; research
R-85).

Two layers: the ``policy_audit_records_no_delete`` trigger refuses a delete unless the owner is
``PURGING``, and this sweep: aged rows of every kind (activity, a terminal command, a removed
device, expired credentials, a security event older than a year) next to the policy audit
records of two households; every registered job runs once; the policy audit records are all
still there and ``ogk audit verify`` is clean. The registered job names are pinned, so a new
job fails here until it is added. A static check: no job module and no ``application/`` module
outside ``audit`` names ``policy_audit_records`` (schema pins and migrations are out of scope
by construction, analysis H2).
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import ogk
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from tests.api.commands.conftest import issue
from tests.api.devices.conftest import Household, enroll_new, remove
from tests.api.policies.conftest import content, publish
from tests.integration.activity.conftest import entries, ingest, new_device
from tests.integration.audit.test_audit_verify_cli import environment, verify

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-125", "FR-076a", "SC-031")]

__all__ = ["environment"]

JOBS = {
    "cleanup_auth",
    "purge_removed_devices",
    "retention_activity",
    "expire_commands",
    "retention_operational",
    "retention_security",
    "privacy_deletions",  # US8 (approved: R-85 job list + the US8 jobs)
    "revoke_deleted_child_devices",  # US8
    "purge_deleted_children",  # US8
    "retention_privacy",  # US8
    "expire_child_requests",  # US10 (approved: R-85 job list, analysis H1)
}
SOURCE = Path(ogk.__file__).parent
TABLE = "policy_audit_records"


def count(db: sqlite3.Connection, table: str) -> int:
    return int(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])  # noqa: S608


def old_security_event(db: sqlite3.Connection, fake_clock: FakeClock) -> str:
    earlier = min(dt.datetime.now(dt.UTC), fake_clock.now())
    stamp = (earlier - dt.timedelta(days=366)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    event_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO security_events (id, type, user_id, device_id, occurred_at, source_ip_enc,"
        " reason_code, created_at) VALUES (?, 'LOGIN_FAILED', NULL, NULL, ?, NULL, NULL, ?)",
        (event_id, stamp, stamp),
    )
    db.commit()
    return event_id


def test_every_job_leaves_the_policy_audit_records_and_their_chains_intact(  # noqa: PLR0917
    environment: Settings,
    business_app: Any,
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for household in (home, neighbour):
        assert publish(bclient, household, 1, content(weekday_quota_min=90)).status_code == 201
    device = new_device(bclient, home)
    ingest(business_app, device, entries(device.event(fake_clock)))
    issue(bclient, home.session, device.agent.device_id, "LOCK")
    removed = enroll_new(bclient, home, fingerprint=f"fp-{uuid.uuid4().hex}")
    assert remove(bclient, home, removed.device_id).status_code == 204
    jobs = business_app.state.container.jobs
    fake_clock.advance(days=1)
    assert jobs.run_once("expire_commands")  # the LOCK is terminal from now on

    fake_clock.advance(days=100)  # everything above is past its 90 days
    old_security_event(db, fake_clock)  # retention_security's part: test_security_retention.py
    before = count(db, TABLE)
    assert before >= 4  # two children created, two policies published

    for name in sorted(jobs.names):
        assert jobs.run_once(name), name

    # the sweep had something to delete, and deleted it
    assert count(db, "activity_events") == 0
    assert count(db, "remote_commands") == 0
    assert db.execute("SELECT 1 FROM devices WHERE id = ?", (removed.device_id,)).fetchone() is None
    # and not one policy audit record
    assert count(db, TABLE) == before
    status, output = verify(capsys)
    assert status == 0, output


def test_the_registered_jobs_are_pinned(business_app: Any) -> None:
    assert set(business_app.state.container.jobs.names) == JOBS


def job_modules() -> dict[str, Path]:
    found: dict[str, Path] = {}
    for path in SOURCE.rglob("*.py"):
        match = re.search(r'^JOB_NAME = "([a-z_]+)"', path.read_text(encoding="utf-8"), re.M)
        if match:
            found[match.group(1)] = path
    return found


def test_no_job_module_and_no_application_module_outside_audit_names_the_table() -> None:
    modules = job_modules()
    assert set(modules) <= JOBS
    application = [
        path
        for path in (SOURCE / "modules").glob("*/application/**/*.py")
        if path.relative_to(SOURCE / "modules").parts[0] != "audit"
    ]
    assert application
    offenders = [
        str(path.relative_to(SOURCE))
        for path in [*modules.values(), *application]
        if TABLE in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
