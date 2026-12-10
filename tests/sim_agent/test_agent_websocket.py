"""The simulated agent on the device WebSocket (task T124; US3.13, US3.15, US3.16; FR-098,
FR-099; websocket-protocol.md §3, §5 - §9; agent-sync-protocol §9).

- ``SimulatedAgent.socket()`` opens the WebSocket with the access token and reads ``hello``.
- ``policy.updated`` makes the agent fetch, verify and apply; a WebSocket heartbeat answered
  ``sync_required`` does the same; ``auth.expiring`` makes it refresh over REST and send
  ``auth.refresh``.
- A handshake refused with 401 ``DEVICE_REVOKED`` wipes the local state like the REST 403.
- Close codes (§7): ``4403`` stops the agent and wipes its local state; ``4409`` (replaced)
  means no reconnection from this instance; ``4400`` waits 30 s, and so does ``1009`` (a frame
  over 64 KiB closed by the transport, Contract Pack v1.3.7); ``4429`` 60 s; ``4401`` refreshes and
  reconnects at once; anything else reconnects with backoff ``min(60 s, 1 s x 2^n) +/- 20 %``,
  reset after 5 minutes of stable connection (§8).
"""

from __future__ import annotations

import random
import shutil
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.agent_sim.client import (
    AgentRevoked,
    Backoff,
    Computer,
    HttpTransport,
    SimulatedAgent,
    SocketClosed,
    WsTransport,
)
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, new_code, revoke
from tests.api.policies.conftest import content, publish
from tests.ws.conftest import on_loop, registry

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-098", "FR-099")]


def new_agent(client: TestClient, path: Path, clock: FakeClock) -> SimulatedAgent:
    return SimulatedAgent(
        HttpTransport(client),
        StateStore(path),
        Computer("fp-ws-agent-0001"),
        ws=WsTransport.over(client),
        rng=random.Random(7),  # noqa: S311 - jitter only
        today=lambda: clock.now().date(),
    )


@pytest.fixture
def agent(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> SimulatedAgent:
    agent = new_agent(bclient, tmp_path / "agent.json", fake_clock)
    agent.enroll(new_code(bclient, home))
    return agent


# ----------------------------------------------------------------------------- reconnection
def test_backoff_doubles_up_to_60_s_with_20_percent_jitter() -> None:
    backoff = Backoff(random.Random(1))  # noqa: S311 - jitter only
    delays = [backoff.next() for _ in range(9)]
    for n, delay in enumerate(delays):
        base = min(60.0, 2.0**n)
        assert 0.8 * base <= delay <= 1.2 * base
    assert len({round(d / min(60.0, 2.0**n), 6) for n, d in enumerate(delays)}) > 1  # jittered
    backoff.connected_for(299)
    assert backoff.next() >= 0.8 * 60
    backoff.connected_for(300)  # stable for 5 minutes: start again from 1 s
    assert backoff.next() <= 1.2


@pytest.mark.parametrize(
    ("code", "expected"),
    [(4409, None), (4400, 30.0), (1009, 30.0), (4429, 60.0), (4401, 0.0)],
)
def test_what_the_agent_does_after_a_close(
    agent: SimulatedAgent, code: int, expected: float | None
) -> None:
    before = agent.state.access_token
    assert agent.after_close(code) == expected
    if code == 4401:
        assert agent.state.access_token != before  # refreshed before reconnecting


@pytest.mark.parametrize("code", [1000, 1001, 1011, 4408])
def test_other_closes_reconnect_with_backoff(agent: SimulatedAgent, code: int) -> None:
    first, second = agent.after_close(code), agent.after_close(code)
    assert first is not None
    assert second is not None
    assert 0.8 <= first <= 1.2
    assert 1.6 <= second <= 2.4


# ----------------------------------------------------------------------------- messages
def test_policy_updated_is_fetched_verified_and_applied(
    bclient: TestClient, home: Household, agent: SimulatedAgent
) -> None:
    with agent.socket() as sock:
        assert sock.hello["latest_effective_revision"] == 1
        # v1.4.0: on connecting the agent sends a heartbeat at once; sync_required for revision 1
        assert sock.connected_heartbeat == "applied"
        assert sock.heartbeat() == "in-sync"
        assert publish(bclient, home, 1, content(weekday_quota_min=75)).status_code == 201
        assert sock.pump() == "policy-applied"
        assert agent.state.applied_revision == 2
        policy = agent.enforced_policy()
        assert policy is not None
        assert policy["screen_time"]["weekday_quota_min"] == 75
        assert sock.heartbeat() == "in-sync"


def test_auth_expiring_is_answered_with_auth_refresh(
    business_app: Any, bclient: TestClient, agent: SimulatedAgent, fake_clock: FakeClock
) -> None:
    with agent.socket() as sock:
        before = agent.state.access_token
        fake_clock.advance(minutes=14)
        on_loop(bclient, registry(business_app).sweep)
        assert sock.pump() == "token-refreshed"
        assert agent.state.access_token != before
        fake_clock.advance(minutes=2)  # past the first token's expiry: the socket stays open
        on_loop(bclient, registry(business_app).sweep)
        assert sock.heartbeat() in ("applied", "in-sync")


def test_4403_stops_the_agent_and_wipes_its_state(
    bclient: TestClient, home: Household, agent: SimulatedAgent, tmp_path: Path
) -> None:
    with agent.socket() as sock:
        assert sock.connected_heartbeat == "applied"  # v1.4.0: a heartbeat at once on connect
        assert revoke(bclient, home, str(agent.state.device_id)).status_code == 200
        with pytest.raises(AgentRevoked):
            sock.pump()
    assert agent.state.removed_by_parent is True
    assert agent.state.access_token is None
    assert agent.state.policy_cache is None
    assert StateStore(tmp_path / "agent.json").load().device_id is None


def test_a_handshake_refused_as_revoked_wipes_the_state_like_rest(
    bclient: TestClient, home: Household, agent: SimulatedAgent, tmp_path: Path
) -> None:
    assert agent.sync_policy() == "applied"
    assert revoke(bclient, home, str(agent.state.device_id)).status_code == 200
    with pytest.raises(AgentRevoked), agent.socket():
        pass  # pragma: no cover - the upgrade is refused
    assert agent.state.removed_by_parent is True
    assert agent.state.access_token is None
    assert agent.state.policy_cache is None
    assert StateStore(tmp_path / "agent.json").load().device_id is None


def test_4409_means_this_instance_does_not_reconnect(
    bclient: TestClient, agent: SimulatedAgent, fake_clock: FakeClock, tmp_path: Path
) -> None:
    shutil.copy(tmp_path / "agent.json", tmp_path / "clone.json")
    clone = new_agent(bclient, tmp_path / "clone.json", fake_clock)
    with agent.socket() as sock, clone.socket():
        with pytest.raises(SocketClosed) as closed:
            sock.pump()
        assert (closed.value.code, closed.value.retry_after) == (4409, None)
