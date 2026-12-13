"""Redelivery through the REST heartbeat (tasks T376, T165; FR-059, FR-060, FR-062; research
R-71, clarified 2026-12-13; agent-sync-protocol §6).

Every heartbeat response lists the device's unacknowledged open commands (``PENDING`` and
``DELIVERED``, seq order, at most 50) and marks the ``PENDING`` ones ``DELIVERED``. A
``DELIVERED`` command stays listed until it is acknowledged, so a dropped response never loses
a command; the agent's ``command_id`` dedup keeps execution at most once. ``EXPIRED`` and
``SUPERSEDED`` commands are never listed.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.api.commands.conftest import issue, read
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    admin,
    db,
    enroll_new,
    home,
    neighbour,
)
from tests.ws.conftest import beat_payload

__all__ = ["admin", "db", "home", "neighbour"]

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-059", "FR-060", "FR-062")]


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


def bearer(device: EnrolledDevice) -> dict[str, str]:
    return {"Authorization": f"Bearer {device.access_token}"}


def heartbeat(client: TestClient, device: EnrolledDevice, clock: FakeClock) -> list[dict[str, Any]]:
    response = client.post(
        f"{API}/device/heartbeats", json=beat_payload(clock), headers=bearer(device)
    )
    assert response.status_code == 200, response.text
    commands: list[dict[str, Any]] = response.json()["commands"]
    return commands


def seed(
    db: sqlite3.Connection, device_id: str, status: str, seq: int, kind: str = "GRANT_EXTRA_TIME"
) -> str:
    command_id = str(uuid.uuid4())
    parent_id = db.execute("SELECT parent_id FROM devices WHERE id = ?", (device_id,)).fetchone()[0]
    closed = {"EXPIRED": "EXPIRY", "SUPERSEDED": "SUPERSEDED"}.get(status)
    db.execute(
        "INSERT INTO remote_commands (id, parent_id, device_id, type, grant_minutes, seq, status,"
        " origin, created_at, expires_at, completed_at, closed_origin) VALUES (?, ?, ?, ?, ?, ?, ?,"
        " 'PARENT', '2026-11-29T07:59:00.000000Z', '2026-11-29T23:00:00.000000Z', ?, ?)",
        (
            command_id,
            parent_id,
            device_id,
            kind,
            15 if kind == "GRANT_EXTRA_TIME" else None,
            seq,
            status,
            "2026-11-29T07:59:30.000000Z" if closed else None,
            closed,
        ),
    )
    db.execute(
        "UPDATE devices SET command_seq = max(command_seq, ?) WHERE id = ?", (seq, device_id)
    )
    return command_id


class Agent:
    """The part of the simulated agent this test needs: it executes a command id once (§6.4)."""

    def __init__(self, client: TestClient, device: EnrolledDevice) -> None:
        self.client, self.device = client, device
        self.executed: list[str] = []

    def handle(self, commands: list[dict[str, Any]]) -> None:
        for command in commands:
            command_id = command["command_id"]
            if command_id in self.executed:
                continue  # already executed: the stored result would be re-sent, nothing else
            base = f"{API}/device/commands/{command_id}"
            assert (
                self.client.post(
                    f"{base}/acknowledgements", headers=bearer(self.device)
                ).status_code
                == 200
            )
            self.executed.append(command_id)
            body = {
                "outcome": "EXECUTED",
                "executed_at": "2026-11-29T08:00:01.000Z",
                "failure_code": None,
            }
            assert (
                self.client.post(
                    f"{base}/results", json=body, headers=bearer(self.device)
                ).status_code
                == 200
            )


def test_expired_and_superseded_commands_are_never_listed(
    bclient: TestClient, device: EnrolledDevice, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    seed(db, device.device_id, "EXPIRED", 1)
    seed(db, device.device_id, "SUPERSEDED", 2, "LOCK")
    assert heartbeat(bclient, device, fake_clock) == []


def test_every_heartbeat_lists_unacknowledged_commands_and_marks_them_delivered(
    bclient: TestClient, home: Household, device: EnrolledDevice, fake_clock: FakeClock
) -> None:
    grant = issue(bclient, home.session, device.device_id, "GRANT_EXTRA_TIME").json()
    lock = issue(bclient, home.session, device.device_id, "LOCK").json()
    listed = heartbeat(bclient, device, fake_clock)
    assert [c["command_id"] for c in listed] == [grant["id"], lock["id"]]
    assert set(listed[0]) == {
        "command_id",
        "seq",
        "type",
        "grant_minutes",
        "created_at",
        "expires_at",
    }
    assert (listed[0]["seq"], listed[0]["grant_minutes"]) == (1, 15)
    for command in (grant, lock):
        assert read(bclient, home.session, command["id"]).json()["status"] == "DELIVERED"


def test_a_dropped_response_is_listed_again_and_executed_once(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    lock = issue(bclient, home.session, device.device_id, "LOCK").json()
    heartbeat(bclient, device, fake_clock)  # the response is lost on the way to the agent
    assert read(bclient, home.session, lock["id"]).json()["status"] == "DELIVERED"
    agent = Agent(bclient, device)
    fake_clock.advance(seconds=60)
    again = heartbeat(bclient, device, fake_clock)
    assert [c["command_id"] for c in again] == [lock["id"]]
    agent.handle(again)
    agent.handle(again)  # a duplicate list changes nothing
    assert agent.executed == [lock["id"]]
    body = read(bclient, home.session, lock["id"]).json()
    assert body["status"] == "EXECUTED"
    assert heartbeat(bclient, device, fake_clock) == []  # acknowledged and done: not listed


def test_an_acknowledged_command_is_no_longer_listed(
    bclient: TestClient, home: Household, device: EnrolledDevice, fake_clock: FakeClock
) -> None:
    lock = issue(bclient, home.session, device.device_id, "LOCK").json()
    assert [c["command_id"] for c in heartbeat(bclient, device, fake_clock)] == [lock["id"]]
    bclient.post(f"{API}/device/commands/{lock['id']}/acknowledgements", headers=bearer(device))
    assert heartbeat(bclient, device, fake_clock) == []


def test_at_most_50_are_listed_and_the_51st_follows(
    bclient: TestClient, device: EnrolledDevice, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    ids = [seed(db, device.device_id, "PENDING", seq) for seq in range(1, 52)]
    listed = [c["command_id"] for c in heartbeat(bclient, device, fake_clock)]
    assert listed == ids[:50]
    bclient.post(f"{API}/device/commands/{ids[0]}/acknowledgements", headers=bearer(device))
    assert [c["command_id"] for c in heartbeat(bclient, device, fake_clock)] == ids[1:51]
