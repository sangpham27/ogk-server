"""The simulated agent's child requests (tasks T442; FR-063, FR-065, FR-067; Contract Pack
v1.8.0 ``childViewCreateRequest``, ``childViewListRequests``; spec US10.1, US10.4, US10.10).

The Tray UI asks through the agent's child-view token (``submit_request``, ``my_requests``); the
agent service never shows the device token to it. The grant of an approved request is an
ordinary ``command.deliver``: the agent executes it like a parent's grant, and the request then
shows the grant ``EXECUTED``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.acceptance.test_q15_requests import decide, get_request
from tests.agent_sim.client import AgentError
from tests.api.devices.conftest import Household
from tests.sim_agent.test_commands import enrolled, make_agent, status_of

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-063", "FR-065", "FR-067")]

KEY = "6f1e2d3c-4b5a-4968-8776-655443322110"


@pytest.fixture
def agent_path(tmp_path: Path) -> Path:
    return tmp_path / "agent.json"


def test_the_agent_submits_and_lists_its_childs_requests(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    time = agent.submit_request("ADDITIONAL_TIME", key=KEY)
    assert (time["type"], time["status"], time["domain"]) == ("ADDITIONAL_TIME", "PENDING", None)
    assert agent.submit_request("ADDITIONAL_TIME", key=KEY) == time  # the replay
    fake_clock.advance(seconds=1)
    site = agent.submit_request("BLOCKED_SITE", domain="m.youtube.com")
    assert site["domain"] == "youtube.com"
    assert [r["id"] for r in agent.my_requests()] == [site["id"], time["id"]]


def test_a_refused_submission_raises_with_its_code(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    for _ in range(3):
        agent.submit_request("ADDITIONAL_TIME")
    with pytest.raises(AgentError) as refused:
        agent.submit_request("ADDITIONAL_TIME")
    assert refused.value.code == "TOO_MANY_PENDING_REQUESTS"


def test_an_approved_requests_grant_is_delivered_and_executed(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    request = agent.submit_request("ADDITIONAL_TIME")
    with agent.socket() as sock:
        approved = decide(bclient, home, request["id"], "approve")
        assert approved.status_code == 200, approved.text
        grant = approved.json()["grant_command"]["command_id"]
        sock.heartbeat()  # bounded: the server pushes before it answers the heartbeat
    assert agent.executions == [grant]
    assert status_of(bclient, home, grant) == "EXECUTED"
    shown = get_request(bclient, home, request["id"]).json()
    assert shown["grant_command"] == {"command_id": grant, "status": "EXECUTED"}
    (mine,) = agent.my_requests()
    assert (mine["status"], mine["grant_command"]["status"]) == ("APPROVED", "EXECUTED")
