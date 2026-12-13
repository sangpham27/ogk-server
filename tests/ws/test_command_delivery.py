"""Command delivery over the device WebSocket (tasks T158, T165; FR-059, FR-062, FR-115,
FR-121; research R-70, R-71; websocket-protocol.md §5.3, §5.4, §6.4, §6.5).

After an issue commits, a connected agent gets ``command.deliver`` (the contract's fields and
``server_time``, nothing naming the parent). The command becomes ``DELIVERED`` only once the
frame was written. On every ``hello`` the device's unacknowledged open commands (``PENDING`` and
``DELIVERED``) are sent in ``seq`` order, at most 6 at a time; the next ones follow each ack,
result or heartbeat. ``command.ack`` and ``command.result`` are answered ``command.ack.ok`` and
``command.result.ok``. A superseded command is cancelled on a connected agent.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.api.commands.conftest import issue, read
from tests.api.devices.conftest import Household
from tests.ws.conftest import WS, WsDevice, beat_payload, device, frame, round_trip

pytestmark = [pytest.mark.ws, pytest.mark.req("FR-059", "FR-062", "FR-115", "FR-121")]

DELIVER_KEYS = {
    "command_id",
    "seq",
    "type",
    "grant_minutes",
    "created_at",
    "expires_at",
    "server_time",
}


def connect(client: TestClient, agent: WsDevice) -> Any:
    return client.websocket_connect(WS, headers={"Authorization": f"Bearer {agent.access_token}"})


def issued(
    client: TestClient, home: Household, agent: WsDevice, kind: str = "LOCK"
) -> dict[str, Any]:
    response = issue(client, home.session, agent.device_id, kind)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def status(client: TestClient, home: Household, command_id: str) -> str:
    value: str = read(client, home.session, command_id).json()["status"]
    return value


def collect(ws: Any, clock: FakeClock) -> list[dict[str, Any]]:
    """Send a heartbeat and return every message before its ack. Bounded: the ack always comes,
    so a missing delivery fails instead of hanging. The gateway tops up the in-flight commands
    before it answers a heartbeat, so those deliveries are among the returned messages."""
    sent = frame("heartbeat", beat_payload(clock))
    ws.send_json(sent)
    messages = []
    while True:
        message = ws.receive_json()
        if message["type"] == "heartbeat.ack" and message["payload"]["in_reply_to"] == sent["id"]:
            return messages
        messages.append(message)


def deliveries(messages: list[dict[str, Any]]) -> list[str]:
    return [m["payload"]["command_id"] for m in messages if m["type"] == "command.deliver"]


# ----------------------------------------------------------------------------- regression
def test_nothing_is_sent_after_an_issue_that_rolled_back(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = device(bclient, home)
    audit = business_app.state.container.business.audit

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the audit write failed")

    monkeypatch.setattr(audit, "record_household_change", fail)
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        with TestClient(
            business_app, base_url="https://testserver", raise_server_exceptions=False
        ) as raw:
            assert issue(raw, home.session, agent.device_id).status_code == 500
        round_trip(ws, fake_clock)  # the next message is the heartbeat's ack: nothing was posted


def test_an_unknown_command_in_an_ack_is_not_found(bclient: TestClient, home: Household) -> None:
    agent = device(bclient, home)
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        sent = frame("command.ack", {"command_id": str(uuid.uuid4()), "seq": 1})
        ws.send_json(sent)
        reply = ws.receive_json()
        assert (reply["type"], reply["payload"]["code"]) == ("error", "NOT_FOUND")
        assert reply["payload"]["in_reply_to"] == sent["id"]


# ----------------------------------------------------------------------------- delivery
def test_a_connected_agent_gets_the_command_right_after_the_issue(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    agent = device(bclient, home)
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        created = issued(bclient, home, agent, "GRANT_EXTRA_TIME")
        messages = collect(ws, fake_clock)
        assert [m["type"] for m in messages] == ["command.deliver"]
        payload = messages[0]["payload"]
        assert set(payload) == DELIVER_KEYS
        assert payload["command_id"] == created["id"]
        assert (payload["seq"], payload["type"], payload["grant_minutes"]) == (
            1,
            "GRANT_EXTRA_TIME",
            15,
        )
        assert (payload["created_at"], payload["expires_at"]) == (
            created["created_at"],
            created["expires_at"],
        )
        assert str(home.session.user_id) not in str(messages)
        # the heartbeat's ack was written after the frame: the mark is in by now
        assert status(bclient, home, created["id"]) == "DELIVERED"


def test_an_offline_command_stays_pending_and_is_delivered_after_hello(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    agent = device(bclient, home)
    created = issued(bclient, home, agent)
    assert status(bclient, home, created["id"]) == "PENDING"  # nothing was written yet
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert deliveries(collect(ws, fake_clock)) == [created["id"]]
        assert status(bclient, home, created["id"]) == "DELIVERED"
    with connect(bclient, agent) as ws:  # DELIVERED is not acknowledged: sent again
        assert ws.receive_json()["type"] == "hello"
        assert deliveries(collect(ws, fake_clock)) == [created["id"]]


def test_unacknowledged_commands_follow_hello_six_at_a_time_in_seq_order(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    agent = device(bclient, home)
    grants = [issued(bclient, home, agent, "GRANT_EXTRA_TIME")["id"] for _ in range(9)]
    headers = {"Authorization": f"Bearer {agent.access_token}"}
    acked = bclient.post(f"{API}/device/commands/{grants[0]}/acknowledgements", headers=headers)
    assert acked.json()["status"] == "ACKNOWLEDGED"
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert deliveries(collect(ws, fake_clock)) == grants[1:7]  # the acknowledged one: not sent
        assert collect(ws, fake_clock) == []  # six in flight: a heartbeat makes no room
        ws.send_json(frame("command.ack", {"command_id": grants[1], "seq": 2}))
        messages = collect(ws, fake_clock)
        assert messages[0]["type"] == "command.ack.ok"
        assert messages[0]["payload"] == {"command_id": grants[1], "status": "ACKNOWLEDGED"}
        assert deliveries(messages) == [grants[7]]
        result = {
            "command_id": grants[2],
            "outcome": "EXECUTED",
            "executed_at": "2026-11-29T08:00:01.000Z",
            "failure_code": None,
        }
        ws.send_json(frame("command.result", result))
        messages = collect(ws, fake_clock)
        assert messages[0]["type"] == "command.result.ok"
        assert messages[0]["payload"] == {"command_id": grants[2], "status": "EXECUTED"}
        assert deliveries(messages) == [grants[8]]
        assert collect(ws, fake_clock) == []  # nothing else is waiting


def test_an_invalid_result_over_the_socket_is_refused_without_echo(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    agent = device(bclient, home)
    created = issued(bclient, home, agent)
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert deliveries(collect(ws, fake_clock)) == [created["id"]]
        bad = {
            "command_id": created["id"],
            "outcome": "FAILED",
            "executed_at": "2026-11-29T08:00:01.000Z",
            "failure_code": "SECRET_TEXT",
        }
        ws.send_json(frame("command.result", bad))
        (reply,) = collect(ws, fake_clock)
        assert (reply["type"], reply["payload"]["code"]) == ("error", "INVALID_MESSAGE")
        assert "SECRET_TEXT" not in str(reply)
    assert status(bclient, home, created["id"]) == "DELIVERED"


def test_a_superseded_command_is_cancelled_on_a_connected_agent(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    agent = device(bclient, home)
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        lock = issued(bclient, home, agent, "LOCK")
        assert deliveries(collect(ws, fake_clock)) == [lock["id"]]
        unlock = issued(bclient, home, agent, "UNLOCK")
        messages = collect(ws, fake_clock)
        assert [m["type"] for m in messages] == ["command.cancelled", "command.deliver"]
        assert messages[0]["payload"] == {"command_id": lock["id"], "reason": "SUPERSEDED"}
        assert deliveries(messages) == [unlock["id"]]
