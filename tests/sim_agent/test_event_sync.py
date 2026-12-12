"""The simulated agent's event queue and upload (tasks T153, T152; FR-052, FR-053a, SC-005,
SC-024; agent-sync-protocol §7, Contract Pack v1.4.1).

- an event gets its ``event_id`` when it is queued, and keeps it through every retry;
- the queue is uploaded at 100 queued events, every 5 minutes (virtual clock) or on reconnect;
- at most 500 events per batch; a 413 ``BATCH_TOO_LARGE`` halves the batch and retries;
- every outcome (ACCEPTED, DUPLICATE, DISCARDED, REJECTED) is final: the event leaves the queue;
- a lost response (the server committed, the reply never arrived) resends the same batch and
  gets DUPLICATE for every event, so nothing is stored twice;
- 429 and 503 keep the queue and wait with the REST backoff (at least ``Retry-After``).
"""

from __future__ import annotations

import datetime as dt
import random
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.events import EventSchedule
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, new_code

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-052", "FR-053a", "SC-005", "SC-024")]

EVENTS = "/device/event-batches"


class Proxy(HttpTransport):
    """Records event uploads and can refuse large batches, drop a reply, or answer 429 / 503."""

    def __init__(self, client: Any) -> None:
        super().__init__(client)
        self.uploads: list[tuple[int, int]] = []  # (events, status)
        self.max_events: int | None = None
        self.drop_next_reply = False
        self.refuse: list[tuple[int, str, str]] = []  # (status, code, retry_after)

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if path != EVENTS:
            return super().request(method, path, **kwargs)
        size = len(kwargs["json_body"]["events"])
        if self.refuse:
            status, code, retry_after = self.refuse.pop(0)
            self.uploads.append((size, status))
            body = {"error": {"code": code, "message": "x", "request_id": "r"}}
            return httpx.Response(status, json=body, headers={"Retry-After": retry_after})
        if self.max_events is not None and size > self.max_events:
            self.uploads.append((size, 413))
            body = {"error": {"code": "BATCH_TOO_LARGE", "message": "x", "request_id": "r"}}
            return httpx.Response(413, json=body)
        response = super().request(method, path, **kwargs)
        self.uploads.append((size, response.status_code))
        if self.drop_next_reply:
            self.drop_next_reply = False
            raise httpx.ReadError("the reply was lost after the commit")
        return response


@pytest.fixture
def proxy(bclient: TestClient) -> Proxy:
    return Proxy(bclient)


@pytest.fixture
def agent(
    bclient: TestClient, home: Household, proxy: Proxy, fake_clock: FakeClock, tmp_path: Path
) -> SimulatedAgent:
    agent = SimulatedAgent(
        proxy,
        StateStore(tmp_path / "agent.json"),
        Computer("fp-events-pc-0001"),
        events=EventSchedule(fake_clock.now),
        rng=random.Random(7),  # noqa: S311 - jitter only
    )
    agent.enroll(new_code(bclient, home))
    assert agent.sync_policy() == "applied"
    return agent


def stored(db: sqlite3.Connection, agent: SimulatedAgent) -> int:
    query = "SELECT count(*) FROM activity_events WHERE device_id = ?"
    return int(db.execute(query, (agent.state.device_id,)).fetchone()[0])


def queue(agent: SimulatedAgent, n: int, **changes: Any) -> list[str]:
    return [agent.record_event("app_start", f"app{i}.exe", **changes) for i in range(n)]


def test_events_keep_their_event_id_and_wait_for_100_or_5_minutes(
    agent: SimulatedAgent,
    proxy: Proxy,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    ids = queue(agent, 3)
    assert [e["event_id"] for e in agent.state.event_queue] == ids
    assert agent.upload_events() == "idle"
    fake_clock.advance(seconds=299)
    assert agent.upload_events() == "idle"
    fake_clock.advance(seconds=1)
    assert agent.upload_events() == "uploaded"
    assert proxy.uploads == [(3, 200)]
    assert agent.state.event_queue == []
    queue(agent, 99)
    assert agent.upload_events() == "idle"
    queue(agent, 1)
    assert agent.upload_events() == "uploaded"  # 100 queued: at once
    assert proxy.uploads[-1] == (100, 200)
    assert stored(db, agent) == 103


def test_a_reconnect_uploads_at_once(agent: SimulatedAgent, proxy: Proxy) -> None:
    queue(agent, 2)
    assert agent.upload_events() == "idle"
    assert agent.upload_events(reconnected=True) == "uploaded"
    assert proxy.uploads == [(2, 200)]


def test_at_most_500_per_batch_and_a_413_halves_the_batch(
    agent: SimulatedAgent, proxy: Proxy, db: sqlite3.Connection
) -> None:
    queue(agent, 1200)
    assert agent.upload_events() == "uploaded"
    assert proxy.uploads == [(500, 200), (500, 200), (200, 200)]
    proxy.uploads.clear()
    proxy.max_events = 200  # a proxy in the way with a smaller limit
    queue(agent, 450)
    assert agent.upload_events() == "uploaded"
    refused = [(450, 413), (225, 413)]
    assert proxy.uploads == [*refused, (112, 200), (112, 200), (112, 200), (112, 200), (2, 200)]
    assert agent.state.event_queue == []
    assert stored(db, agent) == 1650


def test_every_outcome_removes_the_event_from_the_queue(
    agent: SimulatedAgent, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent.record_event("app_start", "minecraft.exe")
    agent.record_event("app_start", "Bad Name.exe")  # REJECTED: never resent
    old = (fake_clock.now() - dt.timedelta(days=95)).strftime("%Y-%m-%dT%H:%M:%SZ")
    agent.record_event("app_start", "game.exe", ts=old)  # DISCARDED
    assert agent.upload_events(reconnected=True) == "uploaded"
    assert agent.last_outcomes == ["ACCEPTED", "REJECTED", "DISCARDED"]
    assert agent.state.event_queue == []
    assert stored(db, agent) == 1


def test_a_lost_reply_resends_the_same_event_ids_and_gets_duplicate(
    agent: SimulatedAgent, proxy: Proxy, db: sqlite3.Connection
) -> None:
    queue(agent, 100)
    proxy.drop_next_reply = True
    assert agent.upload_events() == "uploaded"
    assert proxy.uploads == [(100, 200), (100, 200)]
    assert agent.last_outcomes == ["DUPLICATE"] * 100
    assert agent.state.event_queue == []
    assert stored(db, agent) == 100


@pytest.mark.parametrize(("status", "code"), [(429, "RATE_LIMITED"), (503, "DATABASE_BUSY")])
def test_429_and_503_keep_the_queue_and_back_off(
    agent: SimulatedAgent,
    proxy: Proxy,
    *,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    status: int,
    code: str,
) -> None:
    ids = queue(agent, 100)
    proxy.refuse = [(status, code, "7"), (status, code, "1")]
    assert agent.upload_events() == "backoff"
    first = agent.events_retry_in()
    assert first is not None
    assert first >= 7  # Retry-After is a floor
    assert [e["event_id"] for e in agent.state.event_queue] == ids
    assert agent.upload_events() == "idle"  # still waiting
    fake_clock.advance(seconds=first)
    assert agent.upload_events() == "backoff"
    second = agent.events_retry_in()
    assert second is not None
    assert second >= 8  # the REST backoff grows: 5 s x 2^1 +/- 20 %
    fake_clock.advance(seconds=second)
    assert agent.upload_events() == "uploaded"
    assert [e["event_id"] for e in agent.state.event_queue] == []
    assert stored(db, agent) == 100
