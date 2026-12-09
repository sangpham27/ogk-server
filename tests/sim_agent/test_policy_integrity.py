"""The simulated agent never applies a document it cannot trust (task T313; US3.9, US3.11;
SC-016, SC-018 agent side; agent-sync-protocol §5, §9).

- **One-byte mutation**: a signed document served by the backend, altered at **every** byte
  position of the document, and at every byte of the signature, is rejected each time; the agent
  keeps its last valid policy (revision, document and the copy on disk) in every case. The same
  envelope unaltered is then accepted.
- **Wrong key or device**: an unknown key id, or a validly signed document for another device, is
  rejected the same way.
- **Anti-rollback**: a validly signed document with a lower or equal revision is ignored.
- **Sync**: ``sync_policy`` fetches with ``If-None-Match`` (304 changes nothing), and a heartbeat
  answered ``sync_required`` makes the agent fetch. Offline, the agent keeps enforcing its last
  valid policy (FR-096).
"""

from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import API
from tests.agent_sim.client import (
    Computer,
    HttpTransport,
    PolicyRejected,
    SimulatedAgent,
)
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, new_code
from tests.api.policies.conftest import content, publish

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-039", "FR-044", "FR-096")]


def new_agent(client: Any, path: Path, fingerprint: str) -> SimulatedAgent:
    return SimulatedAgent(HttpTransport(client), StateStore(path), Computer(fingerprint))


def served(client: TestClient, agent: SimulatedAgent) -> dict[str, Any]:
    """The envelope the backend serves the agent's device right now (read past the agent)."""
    response = client.get(
        f"{API}/device/policy", headers={"Authorization": f"Bearer {agent.state.access_token}"}
    )
    assert response.status_code == 200, response.text
    envelope: dict[str, Any] = response.json()
    return envelope


def flipped(encoded: str, position: int) -> str:
    raw = bytearray(base64.b64decode(encoded))
    raw[position] ^= 0x01
    return base64.b64encode(bytes(raw)).decode()


def snapshot(agent: SimulatedAgent, path: Path) -> tuple[int, Any, Any]:
    return agent.state.applied_revision, copy.deepcopy(agent.state.policy_cache), path.read_bytes()


@pytest.fixture
def agent(bclient: TestClient, home: Household, tmp_path: Path) -> SimulatedAgent:
    agent = new_agent(bclient, tmp_path / "agent.json", "fp-integrity-pc-01")
    agent.enroll(new_code(bclient, home))
    return agent


def test_every_one_byte_mutation_is_rejected_and_the_last_valid_policy_is_kept(
    bclient: TestClient, home: Household, agent: SimulatedAgent, tmp_path: Path
) -> None:
    assert agent.sync_policy() == "applied"
    assert agent.state.applied_revision == 1
    assert publish(bclient, home, 1, content(weekday_quota_min=60)).status_code == 201
    newer = served(bclient, agent)  # revision 2: newer than what the agent holds
    assert newer["effective_revision"] == 2
    before = snapshot(agent, tmp_path / "agent.json")

    document_size = len(base64.b64decode(newer["document"]))
    signature_size = len(base64.b64decode(newer["signature"]))
    assert signature_size == 64
    for field, size in (("document", document_size), ("signature", signature_size)):
        for position in range(size):
            altered = {**newer, field: flipped(newer[field], position)}
            with pytest.raises(PolicyRejected) as rejected:
                agent.apply_envelope(altered)
            assert rejected.value.reason == "signature", (field, position)
            assert snapshot(agent, tmp_path / "agent.json") == before, (field, position)

    for key_id in ("k-unknown", ""):
        with pytest.raises(PolicyRejected, match="unknown-key"):
            agent.apply_envelope({**newer, "signing_key_id": key_id})
    assert snapshot(agent, tmp_path / "agent.json") == before

    # The unaltered envelope is accepted: the rejections were the mutations, not the document.
    assert agent.apply_envelope(newer) is not None
    assert agent.state.applied_revision == 2
    assert agent.state.policy_cache is not None
    assert agent.state.policy_cache["screen_time"]["weekday_quota_min"] == 60


def test_another_devices_document_is_rejected(
    bclient: TestClient, home: Household, agent: SimulatedAgent, tmp_path: Path
) -> None:
    other = new_agent(bclient, tmp_path / "other.json", "fp-integrity-pc-02")
    other.enroll(new_code(bclient, home))
    assert agent.sync_policy() == "applied"
    before = snapshot(agent, tmp_path / "agent.json")
    assert publish(bclient, home, 1, content(weekday_quota_min=30)).status_code == 201
    with pytest.raises(PolicyRejected, match="device"):
        agent.apply_envelope(served(bclient, other))
    assert snapshot(agent, tmp_path / "agent.json") == before


def test_a_lower_or_equal_revision_is_ignored(
    bclient: TestClient, home: Household, agent: SimulatedAgent, tmp_path: Path
) -> None:
    assert agent.sync_policy() == "applied"
    first = served(bclient, agent)
    assert publish(bclient, home, 1, content(weekday_quota_min=50)).status_code == 201
    assert agent.sync_policy() == "applied"
    assert agent.state.applied_revision == 2
    before = snapshot(agent, tmp_path / "agent.json")
    for stale in (first, served(bclient, agent)):  # revision 1 (lower), revision 2 (equal)
        assert agent.apply_envelope(stale) is None
        assert snapshot(agent, tmp_path / "agent.json") == before


# ----------------------------------------------------------------------------- sync
def test_sync_uses_the_etag_and_applies_only_newer_documents(
    bclient: TestClient, home: Household, agent: SimulatedAgent
) -> None:
    assert agent.sync_policy() == "applied"
    assert agent.state.policy_etag == '"rev-1"'
    assert agent.sync_policy() == "unchanged"  # 304
    assert publish(bclient, home, 1, content(weekday_quota_min=40)).status_code == 201
    assert agent.sync_policy() == "applied"
    assert (agent.state.applied_revision, agent.state.policy_etag) == (2, '"rev-2"')
    reloaded = StateStore(agent.store.path).load()
    assert (reloaded.applied_revision, reloaded.policy_etag) == (2, '"rev-2"')


class ScriptedTransport:
    """Answers device calls from a script, to drive the agent where the server has no route yet
    (the REST heartbeat arrives with group (g)) or no network at all."""

    def __init__(self, inner: HttpTransport | None, script: dict[str, Any]) -> None:
        self.inner = inner
        self.script = script
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        self.calls.append((method, path, kwargs.get("json_body")))
        answer = self.script.get(path)
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return httpx.Response(200, json=answer)
        assert self.inner is not None
        return self.inner.request(method, path, **kwargs)


def test_a_heartbeat_with_sync_required_makes_the_agent_fetch(
    bclient: TestClient, home: Household, agent: SimulatedAgent
) -> None:
    assert agent.sync_policy() == "applied"
    assert publish(bclient, home, 1, content(weekday_quota_min=20)).status_code == 201
    heartbeat = {
        "server_time": "2026-12-09T10:00:00.000Z",
        "sync_required": True,
        "latest_effective_revision": 2,
        "commands": [],
        "deletion_instructions": [],
        "next_heartbeat_sec": 60,
    }
    scripted = ScriptedTransport(HttpTransport(bclient), {"/device/heartbeats": heartbeat})
    agent.http = scripted  # type: ignore[assignment]
    assert agent.heartbeat() == "applied"
    sent = scripted.calls[0]
    assert sent[:2] == ("POST", "/device/heartbeats")
    assert sent[2] is not None
    assert sent[2]["applied_effective_revision"] == 1
    assert [c[1] for c in scripted.calls] == ["/device/heartbeats", "/device/policy"]
    assert agent.state.applied_revision == 2

    scripted.script["/device/heartbeats"] = {**heartbeat, "sync_required": False}
    scripted.calls.clear()
    assert agent.heartbeat() == "in-sync"
    assert [c[1] for c in scripted.calls] == ["/device/heartbeats"]


def test_offline_the_agent_keeps_enforcing_its_last_valid_policy(
    bclient: TestClient, home: Household, agent: SimulatedAgent, tmp_path: Path
) -> None:
    assert agent.sync_policy() == "applied"
    held = json.dumps(agent.state.policy_cache, sort_keys=True)
    down = httpx.ConnectError("network down")
    agent.http = ScriptedTransport(  # type: ignore[assignment]
        None, {"/device/policy": down, "/device/heartbeats": down}
    )
    for _ in range(3):
        assert agent.sync_policy() == "offline"
        assert agent.heartbeat() == "offline"
    assert json.dumps(agent.enforced_policy(), sort_keys=True) == held
    assert StateStore(tmp_path / "agent.json").load().applied_revision == 1
