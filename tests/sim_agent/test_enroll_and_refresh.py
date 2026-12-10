"""The simulated agent over REST, end to end (tasks T096, T097; quickstart Q3, Q4).

enroll → refresh (also after a lost response) → child-view token for the Tray UI → the parent
revokes → the next request is 403 DEVICE_REVOKED → the agent stops and wipes its local state →
enrolled again with a new code, the same computer becomes a new device.

A copy of an already used refresh token presented by someone else (refresh reuse, US2.12) revokes
the device whether or not that request has a resolvable address, and the agent wipes on its next
request. The revocation is audited with the device as actor and origin ``refresh-reuse``
(constitution 1.1.0, R-39; T308).
"""

from __future__ import annotations

import sqlite3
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
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    get_device,
    new_code,
    refresh,
    remove,
    revoke,
)

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-017", "FR-020", "FR-022", "FR-022a")]
FINGERPRINT = "fp-sim-pc-000001"


@pytest.fixture
def agent(bclient: TestClient, tmp_path: Path) -> SimulatedAgent:
    return SimulatedAgent(
        HttpTransport(bclient), StateStore(tmp_path / "agent.json"), Computer(FINGERPRINT)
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


@pytest.mark.parametrize("with_address", [True, False], ids=["with-address", "without-address"])
def test_a_reused_refresh_token_revokes_the_device_and_the_agent_wipes(  # noqa: PLR0917
    business_app: Any,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    agent: SimulatedAgent,
    with_address: bool,
) -> None:
    device_id = agent.enroll(new_code(bclient, home))
    stolen = agent.state.refresh_token
    assert stolen is not None
    agent.refresh()  # the agent rotates; the copy is now a used token

    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await business_app(scope, receive, send)

    other = bclient if with_address else TestClient(no_peer, base_url="https://testserver")
    reused = refresh(other, EnrolledDevice(device_id, "", stolen), fingerprint=FINGERPRINT)
    assert reused.status_code == 401
    assert reused.json()["error"]["code"] == "REFRESH_REUSED"
    assert get_device(bclient, home, device_id).json()["status"] == "REVOKED"

    with pytest.raises(AgentRevoked):
        agent.refresh()
    assert agent.state.removed_by_parent
    db.row_factory = sqlite3.Row
    (entry,) = db.execute(
        "SELECT actor_type, actor_device_id, source_ip_enc, origin FROM household_audit_records"
        " WHERE action = 'DEVICE_REVOKED' AND target_id = ?",
        (device_id,),
    ).fetchall()
    assert (entry["actor_type"], entry["actor_device_id"], entry["origin"]) == (
        "DEVICE",
        device_id,
        "refresh-reuse",
    )
    assert (entry["source_ip_enc"] is not None) is with_address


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
