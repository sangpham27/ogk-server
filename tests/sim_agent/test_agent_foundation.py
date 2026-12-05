"""The simulated agent's foundation (tasks T087; agent-sync-protocol.md §1, §5, §7 - §9).

- The local state survives a restart; each queued event keeps its ``event_id`` for good; a
  re-delivered command runs once; tombstoned ranges are never uploaded; a wipe leaves only the
  "removed by parent" flag.
- The policy verifier passes the Contract Pack golden vectors (pinned key, own device id,
  anti-rollback).
- The WebSocket transport sends the access token as a Bearer header (exercised against a stand-in
  endpoint until the gateway exists, User Story 3).
- The command line enrolls, refreshes, and reports status without printing a token.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocket

from tests.agent_sim import __main__ as cli
from tests.agent_sim.client import PolicyRejected, PolicyVerifier, WsTransport
from tests.agent_sim.state import AgentState, StateStore
from tests.api.devices.conftest import Household, new_code

pytestmark = pytest.mark.sim_agent

VECTORS = json.loads(
    (
        Path(__file__).resolve().parents[2] / "docs/contract-pack/v1/vectors/policy-vectors.json"
    ).read_text(encoding="utf-8")
)


# --------------------------------------------------------------------- local state
def test_the_state_survives_a_restart_with_stable_event_ids(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "agent.json")
    state = AgentState(device_id="d-1", refresh_token="r-1")
    first = state.queue_event({"type": "APP_USAGE", "occurred_at": "2026-12-05T08:00:00.000Z"})
    store.save(state)

    again = store.load()
    assert again == state
    assert [e["event_id"] for e in again.event_queue] == [first]
    second = again.queue_event({"type": "APP_USAGE", "occurred_at": "2026-12-05T08:05:00.000Z"})
    again.acknowledge_events({first})
    store.save(again)
    assert [e["event_id"] for e in store.load().event_queue] == [second]
    assert not (tmp_path / "agent.json.tmp").exists()  # written atomically


def test_a_redelivered_command_runs_once() -> None:
    state = AgentState()
    assert state.should_execute("cmd-1")
    assert not state.should_execute("cmd-1")
    assert state.should_execute("cmd-2")


def test_tombstoned_events_are_dropped_and_never_queued_for_upload() -> None:
    state = AgentState()
    state.queue_event({"occurred_at": "2026-12-05T08:00:00.000Z"})
    kept = state.queue_event({"occurred_at": "2026-12-05T10:00:00.000Z"})
    state.add_tombstone("2026-12-05T07:00:00.000Z", "2026-12-05T09:00:00.000Z")
    assert [e["event_id"] for e in state.event_queue] == [kept]
    assert state.is_tombstoned({"occurred_at": "2026-12-05T08:30:00.000Z"})


def test_a_wipe_leaves_only_the_removed_flag(tmp_path: Path) -> None:
    state = AgentState(
        device_id="d-1",
        child_id="c-1",
        fingerprint="fp",
        access_token="a",
        refresh_token="r",
        signing_key_id="k1",
        signing_public_key="key",
        applied_revision=4,
        policy_cache={"x": 1},
        executed_command_ids=["cmd"],
        tombstones=[{"range_start": "a", "range_end": "b"}],
        usage_history=[{"used_sec": 60}],
        request_drafts=[{"text": "more time"}],
    )
    state.queue_event({"occurred_at": "z"})
    state.wipe()
    assert state == AgentState(removed_by_parent=True)


# --------------------------------------------------------------------- policy verification
@pytest.mark.parametrize("vector", VECTORS["vectors"], ids=lambda v: v["name"])
def test_the_verifier_passes_the_golden_vectors(vector: dict[str, Any]) -> None:
    verifier = PolicyVerifier({VECTORS["signing_key_id"]: VECTORS["public_key_b64"]})
    state = AgentState(device_id=VECTORS["agent_device_id"])
    envelope = {
        "document": vector["canonical_b64"],
        "signature": vector["signature_b64"],
        "signing_key_id": VECTORS["signing_key_id"],
    }
    expect = vector["expect"]
    if expect.startswith("reject-"):
        with pytest.raises(PolicyRejected) as rejected:
            verifier.verify(state, envelope)
        assert rejected.value.reason == expect.removeprefix("reject-")
        assert state.applied_revision == 0
    elif expect == "accept-then-ignore":
        state.applied_revision = 43
        assert verifier.verify(state, envelope) is None
        assert state.applied_revision == 43
    else:
        document = verifier.verify(state, envelope)
        assert document is not None
        assert state.applied_revision == document["effective_revision"]
        assert verifier.verify(state, envelope) is None  # an equal revision is a no-op


def test_an_unpinned_key_is_rejected() -> None:
    vector = VECTORS["vectors"][0]
    envelope = {
        "document": vector["canonical_b64"],
        "signature": vector["signature_b64"],
        "signing_key_id": "someone-elses-key",
    }
    verifier = PolicyVerifier({VECTORS["signing_key_id"]: VECTORS["public_key_b64"]})
    with pytest.raises(PolicyRejected, match="unknown-key"):
        verifier.verify(AgentState(device_id=VECTORS["agent_device_id"]), envelope)
    assert base64.b64decode(VECTORS["public_key_b64"])  # the pinned key is the pack's test key


# --------------------------------------------------------------------- WebSocket transport
def test_the_websocket_transport_presents_the_access_token() -> None:
    async def echo(websocket: WebSocket) -> None:
        await websocket.accept()
        message = await websocket.receive_json()
        await websocket.send_json({"auth": websocket.headers.get("authorization"), **message})
        await websocket.close()

    stand_in = Starlette(routes=[WebSocketRoute("/api/v1/device/ws", echo)])
    with TestClient(stand_in) as client, WsTransport.over(client).open("/device/ws", "tok") as ws:
        ws.send_json({"type": "HEARTBEAT"})
        assert ws.receive_json() == {"auth": "Bearer tok", "type": "HEARTBEAT"}


# --------------------------------------------------------------------- command line
def test_the_command_line_enrolls_refreshes_and_reports_without_tokens(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def factory(_base_url: str, _verify: bool) -> httpx.Client:
        return TestClient(business_app, base_url="https://testserver")

    state = ["--state", str(tmp_path / "agent.json")]
    assert cli.main([*state, "enroll", new_code(bclient, home)], client_factory=factory) == 0
    assert cli.main([*state, "refresh"], client_factory=factory) == 0
    assert cli.main([*state, "status"]) == 0
    output = capsys.readouterr().out
    saved = StateStore(tmp_path / "agent.json").load()
    assert saved.device_id is not None
    assert saved.device_id in output
    assert "tokens refreshed" in output
    for token in (saved.access_token, saved.refresh_token):
        assert token is not None
        assert token not in output
    assert cli.main([*state, "enroll", "ZZZZ-ZZZZ"], client_factory=factory) == 2
