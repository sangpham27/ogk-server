"""The simulated agent over REST, end to end (tasks T096, T097; quickstart Q3, Q4).

enroll → refresh (also after a lost response) → child-view token for the Tray UI → the parent
revokes → the next request is 403 DEVICE_REVOKED → the agent stops and wipes its local state →
enrolled again with a new code, the same computer becomes a new device.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import PASSWORD, sign_in
from tests.agent_sim.client import (
    AgentRevoked,
    Computer,
    HttpTransport,
    SimulatedAgent,
)
from tests.agent_sim.state import AgentState, StateStore
from tests.api.devices.conftest import Household, get_device, new_code, remove, revoke

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-017", "FR-020", "FR-022")]


@pytest.fixture
def agent(bclient: TestClient, tmp_path: Path) -> SimulatedAgent:
    return SimulatedAgent(
        HttpTransport(bclient), StateStore(tmp_path / "agent.json"), Computer("fp-sim-pc-000001")
    )


def test_enroll_refresh_revoke_wipe_and_enroll_again(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    agent: SimulatedAgent,
    fake_clock: FakeClock,
    tmp_path: Path,
) -> None:
    # Enroll: the identity, tokens and pinned signing key are kept on disk.
    device_id = agent.enroll(new_code(bclient, home))
    saved = StateStore(tmp_path / "agent.json").load()
    assert (saved.device_id, saved.fingerprint) == (device_id, "fp-sim-pc-000001")
    assert saved.signing_public_key

    # Refresh: rotation, and the lost-response retry with the same Idempotency-Key.
    first = agent.state.refresh_token
    agent.refresh()
    assert agent.state.refresh_token != first
    fake_clock.advance(minutes=20)
    agent.refresh(lose_response=True)
    agent.refresh()  # the re-issued pair is valid: no lockout after a network error

    # An expired access token is refreshed transparently on the next device call.
    fake_clock.advance(minutes=16)
    tray = agent.child_view_token()
    me = bclient.get("/api/v1/child-view/me", headers={"Authorization": f"Bearer {tray}"})
    assert me.json()["device_id"] == device_id

    # The parent, signed in again after the idle timeout, revokes: the next request is 403
    # and the agent wipes everything.
    home = Household(sign_in(business_app, "parent@example.test", PASSWORD), home.child_id)
    assert revoke(bclient, home, device_id).status_code == 200
    with pytest.raises(AgentRevoked):
        agent.child_view_token()
    assert agent.state == AgentState(removed_by_parent=True)
    assert StateStore(tmp_path / "agent.json").load() == AgentState(removed_by_parent=True)
    assert device_id.encode() not in (tmp_path / "agent.json").read_bytes()

    # Removed by the parent, the same computer enrolls again as a new device.
    assert remove(bclient, home, device_id).status_code == 204
    again = agent.enroll(new_code(bclient, home))
    assert again != device_id
    assert get_device(bclient, home, device_id).json()["status"] == "REMOVED"
    agent.refresh()


def test_a_refresh_after_revocation_also_wipes(
    bclient: TestClient, home: Household, agent: SimulatedAgent
) -> None:
    device_id = agent.enroll(new_code(bclient, home))
    assert revoke(bclient, home, device_id).status_code == 200
    with pytest.raises(AgentRevoked):
        agent.refresh()
    assert agent.state.removed_by_parent
    assert agent.state.refresh_token is None


def test_a_removed_device_offline_for_days_wipes_on_return(
    bclient: TestClient, home: Household, agent: SimulatedAgent, fake_clock: FakeClock
) -> None:
    device_id = agent.enroll(new_code(bclient, home))
    assert remove(bclient, home, device_id).status_code == 204
    fake_clock.advance(days=10)  # its refresh token would still be valid: 403, not 401
    with pytest.raises(AgentRevoked):
        agent.refresh()
    assert agent.state == AgentState(removed_by_parent=True)
