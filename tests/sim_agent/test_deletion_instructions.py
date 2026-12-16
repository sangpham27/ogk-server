"""The simulated agent's deletion instructions (task T416; agent-sync-protocol §8, §9;
websocket-protocol §5.5, §6.6; US8.5, US8.10 - US8.12; FR-080, FR-079a).

On a ``deletion.instruction`` (WebSocket) or an entry of a REST heartbeat's
``deletion_instructions``, the agent:

- ``ACTIVITY``: deletes its cached events and the usage history of the days in the range, keeps
  today's counter (enforcement keeps counting), adds a local tombstone so an event in the range is
  never uploaded again, then confirms;
- ``CHILD``: stops enforcing and recording, deletes the policy cache, the event queue and all
  usage, then confirms; the server revokes the device, and the agent wipes its state on the next
  ``403 DEVICE_REVOKED`` or the ``4403`` close;
- an unrecognized ``scope`` (``"FUTURE"``) is handled as ``CHILD``, never rejected;
- a repeated instruction is confirmed again, harmlessly.

An agent offline for more than 30 days after its child was deleted is revoked by the job; on its
return it gets ``DEVICE_REVOKED`` (REST or the WebSocket handshake) and wipes its state.
"""

from __future__ import annotations

import datetime as dt
import random
import sqlite3
import uuid
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.agent_sim.client import (
    AgentRevoked,
    Computer,
    HttpTransport,
    SimulatedAgent,
    WsTransport,
)
from tests.agent_sim.events import EventSchedule
from tests.agent_sim.state import StateStore
from tests.agent_sim.usage import UsageReporter
from tests.api.devices.conftest import Household, new_code
from tests.api.privacy.conftest import request_deletion

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-080", "FR-079a")]

ZONE = "Europe/Berlin"  # the household's child (tests/_support/accounts.create_child)


def stamp(instant: dt.datetime) -> str:
    return instant.astimezone(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def make_agent(client: TestClient, path: Path, clock: FakeClock) -> SimulatedAgent:
    return SimulatedAgent(
        HttpTransport(client),
        StateStore(path),
        Computer(f"fp-simdel-{uuid.uuid4().hex}"),
        ws=WsTransport.over(client),
        rng=random.Random(8),  # noqa: S311 - jitter only
        today=lambda: clock.now().astimezone(ZoneInfo(ZONE)).date(),
        clock=clock.now,
        usage=UsageReporter(clock.now, ZONE),
        events=EventSchedule(clock.now),
    )


@pytest.fixture
def agent(bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path) -> Any:
    simulated = make_agent(bclient, tmp_path / "agent.json", fake_clock)
    simulated.enroll(new_code(bclient, home))
    simulated.sync_policy()
    return simulated


def with_history(agent: SimulatedAgent, clock: FakeClock) -> dt.date:
    """Two earlier days of usage, today's counter, and two cached events of the last hour."""
    assert agent.usage is not None
    today = agent.usage.today()
    agent.usage.record(today - dt.timedelta(days=3), 600)
    agent.usage.record(today - dt.timedelta(days=1), 300)
    agent.usage.add(120)
    for minutes in (50, 20):
        agent.record_event(
            "APP_STARTED", "game.exe", ts=stamp(clock.now() - dt.timedelta(minutes=minutes))
        )
    return today


def instruction_statuses(db: sqlite3.Connection, device_id: str) -> list[str]:
    rows = db.execute(
        "SELECT status FROM device_deletion_instructions WHERE device_id = ?", (device_id,)
    ).fetchall()
    return [str(r[0]) for r in rows]


def delete_activity(client: TestClient, home: Household) -> dict[str, Any]:
    response = request_deletion(client, home.session, home.child_id)
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def delete_child(client: TestClient, home: Household) -> None:
    response = client.delete(f"{API}/children/{home.child_id}", headers=home.session.headers())
    assert response.status_code == 202, response.text


class Recorder:
    """A confirmation channel that records what the agent confirms."""

    def __init__(self) -> None:
        self.confirmed: list[str] = []

    def confirm(self, instruction_id: str) -> str:
        self.confirmed.append(instruction_id)
        return "CONFIRMED"


# ----------------------------------------------------------------------------- ACTIVITY
def test_an_activity_instruction_over_rest_deletes_the_cached_range_and_confirms(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent: Any,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    today = with_history(agent, fake_clock)
    fake_clock.advance(seconds=60)
    delete_activity(bclient, home)
    agent.heartbeat()
    assert instruction_statuses(db, agent.state.device_id) == ["CONFIRMED"]
    assert agent.state.event_queue == []
    assert agent.usage.history() == {today: 120}  # today's counter stays
    assert len(agent.state.tombstones) == 1
    assert agent.state.enforcing
    assert agent.state.recording
    assert agent.enforced_policy() is not None
    # An event of the deleted range is never queued again; a new one is.
    assert (
        agent.record_event(
            "APP_STARTED", "game.exe", ts=stamp(fake_clock.now() - dt.timedelta(minutes=5))
        )
        == ""
    )
    fake_clock.advance(seconds=60)
    assert agent.record_event("APP_STARTED", "game.exe") != ""
    assert len(agent.state.event_queue) == 1


def test_an_activity_instruction_over_the_websocket_is_confirmed(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent: Any,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    with_history(agent, fake_clock)
    with agent.socket() as socket:
        fake_clock.advance(seconds=60)
        delete_activity(bclient, home)
        assert socket.pump() == "deletion-CONFIRMED"
    assert instruction_statuses(db, agent.state.device_id) == ["CONFIRMED"]
    assert agent.state.event_queue == []


def test_a_repeated_instruction_is_confirmed_again_harmlessly(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent: Any,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    fake_clock.advance(seconds=60)
    delete_activity(bclient, home)
    agent.heartbeat()
    (row,) = db.execute(
        "SELECT i.id, i.deletion_request_id, r.child_id FROM device_deletion_instructions i"
        " JOIN data_deletion_requests r ON r.id = i.deletion_request_id"
    ).fetchall()
    again = {
        "instruction_id": row[0], "deletion_request_id": row[1], "child_id": row[2],
        "scope": "ACTIVITY", "range_start": None, "range_end": stamp(fake_clock.now()),
    }  # fmt: skip
    assert agent.process_deletion(again, agent.rest_deletions()) == "CONFIRMED"
    assert len(agent.state.tombstones) == 1


# ----------------------------------------------------------------------------- CHILD
def test_a_child_instruction_over_rest_stops_the_agent_then_the_device_is_wiped(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent: Any,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    with_history(agent, fake_clock)
    device_id = agent.state.device_id
    delete_child(bclient, home)
    agent.heartbeat()
    assert instruction_statuses(db, device_id) == ["CONFIRMED"]
    assert not agent.state.enforcing
    assert not agent.state.recording
    assert agent.state.policy_cache is None
    assert agent.enforced_policy() is None
    assert agent.state.event_queue == []
    assert agent.usage.history() == {}
    assert agent.record_event("APP_STARTED", "game.exe") == ""
    with pytest.raises(AgentRevoked):
        agent.heartbeat()  # the confirmation revoked the device
    assert agent.state.device_id is None
    assert agent.state.removed_by_parent


def test_a_child_instruction_over_the_websocket_is_confirmed_then_closed_4403(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent: Any,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    device_id = agent.state.device_id
    with agent.socket() as socket:
        delete_child(bclient, home)
        assert socket.pump() == "deletion-CONFIRMED"
        assert not agent.state.enforcing
        with pytest.raises(AgentRevoked):
            socket.pump()
    assert instruction_statuses(db, device_id) == ["CONFIRMED"]
    assert agent.state.device_id is None


def test_an_unknown_scope_is_handled_as_child_and_not_rejected(
    fake_clock: FakeClock, agent: Any
) -> None:
    with_history(agent, fake_clock)
    channel = Recorder()
    instruction = {
        "instruction_id": str(uuid.uuid4()), "deletion_request_id": str(uuid.uuid4()),
        "child_id": agent.state.child_id, "scope": "FUTURE", "range_start": None,
        "range_end": stamp(fake_clock.now()),
    }  # fmt: skip
    assert agent.process_deletion(instruction, channel) == "CONFIRMED"
    assert channel.confirmed == [instruction["instruction_id"]]
    assert not agent.state.enforcing
    assert not agent.state.recording
    assert agent.state.policy_cache is None
    assert agent.usage.history() == {}


# ----------------------------------------------------------------------------- offline 30 days
def test_an_agent_offline_past_30_days_is_revoked_and_wipes_on_rest(  # regression: holds today
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock, agent: Any
) -> None:
    delete_child(bclient, home)
    fake_clock.advance(days=31)
    assert business_app.state.container.jobs.run_once("revoke_deleted_child_devices")
    with pytest.raises(AgentRevoked):
        agent.heartbeat()
    assert agent.state.device_id is None
    assert agent.state.removed_by_parent


def test_an_agent_offline_past_30_days_is_revoked_and_wipes_on_the_websocket(  # regression
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock, agent: Any
) -> None:
    delete_child(bclient, home)
    fake_clock.advance(days=31)
    assert business_app.state.container.jobs.run_once("revoke_deleted_child_devices")
    with pytest.raises(AgentRevoked):
        agent.refresh()  # its access token expired long ago: the refresh is refused 403
    assert agent.state.device_id is None
