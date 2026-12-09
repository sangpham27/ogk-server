"""Offline policy synchronization (task T125, lock-in; US3.20; FR-096; agent-sync-protocol §5).

- Two publishes while the agent is offline: heartbeat and fetch answer ``offline`` and the agent
  keeps enforcing its last valid signed policy, exemptions included.
- Back online, the first heartbeat answers ``sync_required`` and only the latest revision
  arrives: the agent goes from revision 1 straight to 3, and the old revision-1 envelope offered
  again is ignored (no lower or equal revision is ever applied).
- Offline for any length of time (an hour up to a year on the virtual clock), the enforced
  document stays the same, with its exemptions still reachable.
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, new_code
from tests.api.policies.conftest import content, publish

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-096")]

EXEMPT = "portal.sync-school.example"


class Network(HttpTransport):
    """A transport that can be cut: offline, every request fails like a dropped connection."""

    def __init__(self, client: Any) -> None:
        super().__init__(client)
        self.online = True

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        if not self.online:
            raise httpx.ConnectError("offline")
        return super().request(method, path, **kwargs)


@pytest.fixture
def network(bclient: TestClient) -> Network:
    return Network(bclient)


@pytest.fixture
def agent(
    bclient: TestClient,
    home: Household,
    *,
    network: Network,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    tmp_path: Path,
) -> SimulatedAgent:
    db.execute(  # a synthetic exemption, present in the first document the agent receives
        "INSERT INTO exempted_resources (id, kind, value, include_subdomains, purpose, label)"
        " VALUES (?, 'DOMAIN', ?, 1, 'EDUCATION', 'School portal (test)')",
        (str(uuid.uuid4()), EXEMPT),
    )
    db.commit()
    agent = SimulatedAgent(
        network,
        StateStore(tmp_path / "agent.json"),
        Computer("fp-offline-sync-0001"),
        today=lambda: fake_clock.now().date(),
    )
    agent.enroll(new_code(bclient, home))
    assert agent.sync_policy() == "applied"
    return agent


def exempted(agent: SimulatedAgent) -> set[str]:
    policy = agent.enforced_policy()
    assert policy is not None
    return {e["value"] for e in policy["exemptions"]}


def test_offline_publishes_arrive_as_the_latest_only(
    bclient: TestClient,
    home: Household,
    network: Network,
    agent: SimulatedAgent,
    fake_clock: FakeClock,
) -> None:
    first = bclient.get(
        f"{API}/device/policy", headers={"Authorization": f"Bearer {agent.state.access_token}"}
    ).json()
    enforced = agent.enforced_policy()
    applied = [agent.state.applied_revision]
    assert applied == [1]
    assert EXEMPT in exempted(agent)

    network.online = False
    assert publish(bclient, home, 1, content(weekday_quota_min=70)).status_code == 201
    assert publish(bclient, home, 2, content(weekday_quota_min=80)).status_code == 201
    for _ in range(3):
        fake_clock.advance(minutes=5)
        assert agent.heartbeat() == "offline"
        assert agent.sync_policy() == "offline"
        assert agent.enforced_policy() == enforced
    applied.append(agent.state.applied_revision)

    network.online = True
    assert agent.heartbeat() == "applied"  # the first heartbeat back online
    applied.append(agent.state.applied_revision)
    assert applied == [1, 1, 3]
    policy = agent.enforced_policy()
    assert policy is not None
    assert policy["screen_time"]["weekday_quota_min"] == 80
    assert EXEMPT in exempted(agent)

    assert agent.apply_envelope(first) is None  # revision 1 again: ignored
    assert agent.state.applied_revision == 3
    assert agent.heartbeat() == "in-sync"


@pytest.mark.parametrize("offline_for", ["1h", "1d", "30d", "365d"])
def test_offline_enforcement_lasts_any_length_of_time(
    network: Network, agent: SimulatedAgent, fake_clock: FakeClock, offline_for: str
) -> None:
    enforced = agent.enforced_policy()
    network.online = False
    amount, unit = int(offline_for[:-1]), offline_for[-1]
    fake_clock.advance(minutes=amount * 60) if unit == "h" else fake_clock.advance(days=amount)
    assert agent.heartbeat() == "offline"
    assert agent.enforced_policy() == enforced
    assert agent.state.applied_revision == 1
    assert EXEMPT in exempted(agent)
    # The policy on disk is the same: a restart keeps enforcing it.
    reloaded = StateStore(agent.store.path).load()
    assert reloaded.policy_cache == enforced
