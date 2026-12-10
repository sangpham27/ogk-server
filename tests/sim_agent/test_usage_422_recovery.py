"""A bad usage entry never blocks policy sync (task T317; US3.19; FR-095; R-45, R-48;
agent-sync-protocol §6, Contract Pack v1.3.2).

The simulated agent reports usage with ``UsageReporter`` on the injectable clock: today's running
counter as ``usage`` and earlier days as ``usage_backfill``. One invalid backfill entry is queued,
then the parent publishes. The heartbeat is refused with 422; the agent drops exactly the entries
named in ``details[].field`` and resends at once; the retry gets ``sync_required``, the agent
fetches and holds the new version, and the valid entries are stored.

A bad ``usage`` for today is never dropped or reset (Contract Pack v1.3.6): the agent clamps the
reported value into 0 - 86 400 and resends at once; its local counter and its enforcement stay
as they were, and the value the server stored is never lowered.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.state import StateStore
from tests.agent_sim.usage import UsageReporter
from tests.api.devices.conftest import Household, new_code
from tests.api.policies.conftest import content, publish

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-095")]


class Recording(HttpTransport):
    def __init__(self, client: Any) -> None:
        super().__init__(client)
        self.calls: list[tuple[str, int]] = []

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        response = super().request(method, path, **kwargs)
        self.calls.append((path, response.status_code))
        return response


@pytest.fixture
def transport(bclient: TestClient) -> Recording:
    return Recording(bclient)


@pytest.fixture
def agent(
    bclient: TestClient,
    home: Household,
    transport: Recording,
    fake_clock: FakeClock,
    tmp_path: Path,
) -> SimulatedAgent:
    reporter = UsageReporter(fake_clock.now, "Europe/Berlin")
    agent = SimulatedAgent(
        transport,
        StateStore(tmp_path / "agent.json"),
        Computer("fp-usage-pc-0001"),
        usage=reporter,
    )
    agent.enroll(new_code(bclient, home))
    assert agent.sync_policy() == "applied"
    transport.calls.clear()
    return agent


def stored(db: sqlite3.Connection, agent: SimulatedAgent) -> dict[str, int]:
    rows = db.execute(
        "SELECT local_date, used_sec FROM device_daily_usage WHERE device_id = ?",
        (agent.state.device_id,),
    )
    return {str(d): int(s) for d, s in rows}


def days_ago(clock: FakeClock, n: int) -> dt.date:
    return clock.now().astimezone(ZoneInfo("Europe/Berlin")).date() - dt.timedelta(days=n)


def test_one_bad_backfill_entry_is_dropped_and_the_new_version_still_arrives(
    bclient: TestClient,
    home: Household,
    *,
    agent: SimulatedAgent,
    transport: Recording,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    assert agent.usage is not None
    agent.usage.add(500)  # today's running counter
    agent.usage.record(days_ago(fake_clock, 3), 400)
    agent.usage.record(days_ago(fake_clock, 1), 86_401)  # invalid: more than a day
    agent.usage.record(days_ago(fake_clock, 2), 300)
    assert publish(bclient, home, 1, content(weekday_quota_min=45)).status_code == 201

    assert agent.heartbeat() == "applied"
    assert transport.calls == [
        ("/device/heartbeats", 422),
        ("/device/heartbeats", 200),
        ("/device/policy", 200),
    ]
    assert agent.state.applied_revision == 2
    assert agent.state.policy_cache is not None
    assert agent.state.policy_cache["source"]["version"] == 2
    assert stored(db, agent) == {
        days_ago(fake_clock, 0).isoformat(): 500,
        days_ago(fake_clock, 2).isoformat(): 300,
        days_ago(fake_clock, 3).isoformat(): 400,
    }
    assert days_ago(fake_clock, 1) not in agent.usage.history()

    transport.calls.clear()
    assert agent.heartbeat() == "in-sync"
    assert transport.calls == [("/device/heartbeats", 200)]


def test_a_bad_count_for_today_is_clamped_in_the_report_only(
    bclient: TestClient,
    home: Household,
    *,
    agent: SimulatedAgent,
    transport: Recording,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    assert agent.usage is not None
    agent.usage.add(5_000)
    assert agent.heartbeat() == "in-sync"
    today = days_ago(fake_clock, 0).isoformat()
    assert stored(db, agent) == {today: 5_000}

    agent.usage.add(85_000)  # 90 000 s: more than a day, a buggy count
    agent.usage.record(days_ago(fake_clock, 1), 1_000)
    enforced_before = (agent.usage.used_today(), agent.remaining_today_sec())
    assert enforced_before == (90_000, 0)
    assert publish(bclient, home, 1, content(weekday_quota_min=40)).status_code == 201
    transport.calls.clear()

    assert agent.heartbeat() == "applied"
    assert [c[1] for c in transport.calls] == [422, 200, 200]
    assert agent.state.applied_revision == 2
    # The local counter and enforcement are unchanged; no fresh daily quota.
    assert (agent.usage.used_today(), agent.remaining_today_sec()) == enforced_before
    # The server got the clamped value: raised to the maximum, never lowered.
    assert stored(db, agent) == {today: 86_400, days_ago(fake_clock, 1).isoformat(): 1_000}

    # Later heartbeats keep reporting the clamped value: no 422 loop, nothing lowered.
    transport.calls.clear()
    agent.usage.add(10)
    assert agent.heartbeat() == "in-sync"
    assert transport.calls == [("/device/heartbeats", 200)]
    assert agent.usage.used_today() == 90_010
    assert stored(db, agent)[today] == 86_400
