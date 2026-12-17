"""Restart and expiry, on the virtual clock (tasks T159, T378; FR-062, FR-120; SC-028, SC-029;
research R-73).

``PENDING`` commands are stored, so they survive an app re-creation and reach the agent on its
next heartbeat. An open command whose ``expires_at`` has passed is ``EXPIRED``: the
``expire_commands`` job (every 10 s, through the job lease) stores it with ``closed_origin =
'EXPIRY'`` and ``completed_at = expires_at`` and pushes nothing; between runs, every write path
(ack, result, delivery) stores it the same way, and nothing overdue is ever delivered.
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

from ogk.bootstrap import build_container
from ogk.main import create_app
from ogk.modules.commands.application import expiry
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.platform.logging import JsonFormatter
from tests._support.accounts import API
from tests.api.commands.conftest import issue
from tests.api.devices.conftest import EnrolledDevice, Household, enroll_new
from tests.integration.commands.conftest import command_row
from tests.ws.conftest import beat_payload

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-062", "FR-120", "SC-028", "SC-029")]

JOB = "expire_commands"
STORED = "%Y-%m-%dT%H:%M:%S.%fZ"


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


def bearer(device: EnrolledDevice) -> dict[str, str]:
    return {"Authorization": f"Bearer {device.access_token}"}


def heartbeat(client: TestClient, device: EnrolledDevice, clock: FakeClock) -> list[str]:
    response = client.post(
        f"{API}/device/heartbeats", json=beat_payload(clock), headers=bearer(device)
    )
    assert response.status_code == 200, response.text
    return [c["command_id"] for c in response.json()["commands"]]


def issued(client: TestClient, home: Household, device: EnrolledDevice, kind: str = "LOCK") -> str:
    response = issue(client, home.session, device.device_id, kind)
    assert response.status_code == 201, response.text
    command_id: str = response.json()["id"]
    return command_id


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


# ----------------------------------------------------------------------------- regression
def test_pending_commands_survive_a_restart_and_reach_the_next_heartbeat(
    home: Household,
    device: EnrolledDevice,
    bclient: TestClient,
    *,
    settings: Settings,
    fake_clock: FakeClock,
    fast_hasher: Any,
    db: sqlite3.Connection,
) -> None:
    lock = issued(bclient, home, device)
    again = create_app(settings, build_container(settings, clock=fake_clock, hasher=fast_hasher))
    with TestClient(again, base_url="https://testserver") as client:
        assert heartbeat(client, device, fake_clock) == [lock]
    assert command_row(db, lock)["status"] == "DELIVERED"


def test_a_stored_or_due_expired_command_is_never_delivered(
    bclient: TestClient, home: Household, device: EnrolledDevice, fake_clock: FakeClock
) -> None:
    issued(bclient, home, device)
    fake_clock.advance(minutes=10)
    assert heartbeat(bclient, device, fake_clock) == []


@pytest.mark.parametrize("path", ["acknowledgements", "results"])
def test_an_ack_or_result_stores_the_lazy_expiry(
    bclient: TestClient,
    home: Household,
    *,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    path: str,
) -> None:
    lock = issued(bclient, home, device)
    fake_clock.advance(minutes=11)
    body = {"outcome": "EXECUTED", "executed_at": "2026-11-29T08:11:00.000Z"}
    answer = bclient.post(f"{API}/device/commands/{lock}/{path}", json=body, headers=bearer(device))
    assert answer.json()["status"] == "EXPIRED"
    row = command_row(db, lock)
    assert (row["status"], row["closed_origin"]) == ("EXPIRED", "EXPIRY")
    assert row["completed_at"] == (fake_clock.now() - dt.timedelta(minutes=1)).strftime(STORED)


# ----------------------------------------------------------------------------- the job
def test_the_job_runs_every_10_seconds() -> None:
    assert expiry.JOB_NAME == JOB
    assert expiry.INTERVAL_SECONDS == 10  # SC-029: stored EXPIRED within 15 s


@pytest.mark.req("FR-065")  # US10 reuses the grant expiry (T428)
def test_the_job_expires_overdue_open_commands_at_their_expiry_time(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    *,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    logs: list[logging.LogRecord],
) -> None:
    pending = issued(bclient, home, device, "GRANT_EXTRA_TIME")
    delivered = issued(bclient, home, device, "LOCK")
    heartbeat(bclient, device, fake_clock)  # both DELIVERED now
    acked = issued(bclient, home, device, "GRANT_EXTRA_TIME")
    bclient.post(f"{API}/device/commands/{acked}/acknowledgements", headers=bearer(device))
    db.execute(  # the grants expire at midnight: make them due with the LOCK
        "UPDATE remote_commands SET expires_at = ? WHERE id IN (?, ?)",
        ((fake_clock.now() + dt.timedelta(minutes=10)).strftime(STORED), pending, acked),
    )
    fake_clock.advance(minutes=1)
    fresh = issued(bclient, home, device, "GRANT_EXTRA_TIME")  # not due
    pushes: list[Any] = []
    commands = business_app.state.container.business.commands
    real = commands.ctx.notifier

    class Recorder:
        def deliver(self, command: Any) -> None:
            pushes.append(("deliver", command.id))

        def cancelled(self, device_id: Any, ids: Any) -> None:
            pushes.append(("cancelled", list(ids)))

    commands.ctx.notifier = Recorder()
    try:
        fake_clock.advance(minutes=9, seconds=5)
        assert business_app.state.container.jobs.run_once(JOB)
    finally:
        commands.ctx.notifier = real
    due = (fake_clock.now() - dt.timedelta(seconds=5)).strftime(STORED)
    for command_id in (pending, delivered, acked):
        row = command_row(db, command_id)
        assert (row["status"], row["closed_origin"], row["completed_at"]) == (
            "EXPIRED",
            "EXPIRY",
            due,
        )
    assert command_row(db, fresh)["status"] == "PENDING"
    assert pushes == []  # the agent checks expires_at itself (websocket §6.4 rule 2)
    lines = [json.loads(JsonFormatter().format(r)) for r in logs if r.msg == "expiry run"]
    (line,) = lines
    assert line["job"] == JOB
    assert line["details"] == {
        "actor": "SYSTEM",
        "origin": "job:expire_commands",
        "run_at": fake_clock.now().isoformat(),
        "expired_commands": 3,
    }
    text = json.dumps(line)
    assert device.device_id not in text
    assert pending not in text


def test_a_run_that_changes_nothing_writes_no_log_entry(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    logs: list[logging.LogRecord],
) -> None:
    issued(bclient, home, device)
    assert business_app.state.container.jobs.run_once(JOB)
    assert [r for r in logs if r.msg == "expiry run"] == []


def test_a_heartbeat_stores_the_lazy_expiry_of_what_it_does_not_deliver(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    lock = issued(bclient, home, device)
    fake_clock.advance(minutes=10, seconds=3)
    assert heartbeat(bclient, device, fake_clock) == []
    row = command_row(db, lock)
    assert (row["status"], row["closed_origin"]) == ("EXPIRED", "EXPIRY")
    assert row["completed_at"] == (fake_clock.now() - dt.timedelta(seconds=3)).strftime(STORED)
