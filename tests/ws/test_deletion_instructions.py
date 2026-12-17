"""Deletion instructions over the device WebSocket (task T184; FR-080, FR-081, FR-128; research
R-91; websocket-protocol.md §5.5, §6.6; Contract Pack v1.7.0 ``DeletionConfirmation``).

After a deletion request commits, a connected agent gets ``deletion.instruction`` (exactly the
contract's payload); the instruction becomes ``DELIVERED`` once the frame was written. An offline
device gets its open instructions after ``hello``, and any not yet posted on the connection
after each heartbeat, until they are settled. ``deletion.confirm`` moves an open instruction to
``CONFIRMED`` with the server's time and is answered ``deletion.confirm.ok {instruction_id,
status}``; a repeat gets the same reply and changes nothing. Another device's or an unknown
instruction is ``error NOT_FOUND``. A confirmed instruction is never sent again.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.privacy.application.ports import NoInstructionNotifier
from ogk.platform.clock import FakeClock
from tests.api.devices.conftest import Household
from tests.api.privacy.conftest import read_deletion, request_deletion
from tests.ws.conftest import WS, WsDevice, beat_payload, device, frame, parse_time, round_trip

pytestmark = [pytest.mark.ws, pytest.mark.req("FR-080", "FR-081", "FR-128")]

INSTRUCTION_KEYS = {
    "instruction_id",
    "deletion_request_id",
    "child_id",
    "scope",
    "range_start",
    "range_end",
}


def connect(client: TestClient, agent: WsDevice) -> Any:
    return client.websocket_connect(WS, headers={"Authorization": f"Bearer {agent.access_token}"})


def requested(client: TestClient, home: Household) -> str:
    response = request_deletion(client, home.session, home.child_id)
    assert response.status_code == 202, response.text
    deletion_id: str = response.json()["id"]
    return deletion_id


def instruction_of(db: sqlite3.Connection, deletion_id: str, agent: WsDevice) -> str:
    row = db.execute(
        "SELECT id FROM device_deletion_instructions"
        " WHERE deletion_request_id = ? AND device_id = ?",
        (deletion_id, agent.device_id),
    ).fetchone()
    return str(row[0])


def device_states(
    client: TestClient, home: Household, deletion_id: str
) -> dict[str, tuple[str, str | None]]:
    body = read_deletion(client, home.session, deletion_id).json()
    return {d["device_id"]: (d["status"], d["confirmed_at"]) for d in body["devices"]}


def collect(ws: Any, clock: FakeClock) -> list[dict[str, Any]]:
    """Send a heartbeat; every message before its ack (the ack always comes: no hang)."""
    sent = frame("heartbeat", beat_payload(clock))
    ws.send_json(sent)
    messages = []
    while True:
        message = ws.receive_json()
        if message["type"] == "heartbeat.ack" and message["payload"]["in_reply_to"] == sent["id"]:
            return messages
        messages.append(message)


def instructions(messages: list[dict[str, Any]]) -> list[str]:
    return [m["payload"]["instruction_id"] for m in messages if m["type"] == "deletion.instruction"]


def confirm(ws: Any, instruction_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    sent = frame(
        "deletion.confirm",
        {"instruction_id": instruction_id, "deleted_at": "2026-11-29T07:00:00.000Z"},
    )
    ws.send_json(sent)
    reply: dict[str, Any] = ws.receive_json()
    return sent, reply


# ----------------------------------------------------------------------------- delivery
def test_a_connected_agent_gets_the_instruction_right_after_the_request(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent = device(bclient, home)
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        deletion_id = requested(bclient, home)
        messages = collect(ws, fake_clock)
        assert [m["type"] for m in messages] == ["deletion.instruction"]
        payload = messages[0]["payload"]
        assert set(payload) == INSTRUCTION_KEYS
        tombstone_end = db.execute("SELECT range_end FROM deletion_tombstones").fetchone()[0]
        assert payload == {
            "instruction_id": instruction_of(db, deletion_id, agent),
            "deletion_request_id": deletion_id,
            "child_id": home.child_id,
            "scope": "ACTIVITY",
            "range_start": None,  # all data
            "range_end": payload["range_end"],
        }
        assert parse_time(payload["range_end"]) == parse_time(tombstone_end)
        assert str(home.session.user_id) not in str(messages)
        # The heartbeat's ack was written after the frame: the written mark is in by now.
        assert device_states(bclient, home, deletion_id)[agent.device_id] == ("DELIVERED", None)


def test_an_offline_device_gets_its_instruction_after_hello_until_confirmed(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent = device(bclient, home)
    deletion_id = requested(bclient, home)
    assert device_states(bclient, home, deletion_id)[agent.device_id] == ("PENDING", None)
    instruction_id = instruction_of(db, deletion_id, agent)
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert instructions(collect(ws, fake_clock)) == [instruction_id]
        assert collect(ws, fake_clock) == []  # posted once per connection
    assert device_states(bclient, home, deletion_id)[agent.device_id][0] == "DELIVERED"
    with connect(bclient, agent) as ws:  # not confirmed: sent again
        assert ws.receive_json()["type"] == "hello"
        assert instructions(collect(ws, fake_clock)) == [instruction_id]


def test_a_heartbeat_tops_up_an_instruction_that_was_not_pushed(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    agent = device(bclient, home)
    privacy = business_app.state.container.business.privacy
    real = privacy.ctx.notifier
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        object.__setattr__(privacy.ctx, "notifier", NoInstructionNotifier())  # a lost push
        try:
            deletion_id = requested(bclient, home)
        finally:
            object.__setattr__(privacy.ctx, "notifier", real)
        assert instructions(collect(ws, fake_clock)) == [instruction_of(db, deletion_id, agent)]


# ----------------------------------------------------------------------------- confirmation
def test_a_confirmation_settles_the_instruction_with_the_servers_time(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent = device(bclient, home)
    deletion_id = requested(bclient, home)
    instruction_id = instruction_of(db, deletion_id, agent)
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert instructions(collect(ws, fake_clock)) == [instruction_id]
        fake_clock.advance(seconds=30)
        confirmed_at = fake_clock.now()
        _, reply = confirm(ws, instruction_id)
        assert reply["type"] == "deletion.confirm.ok"
        assert reply["payload"] == {"instruction_id": instruction_id, "status": "CONFIRMED"}
        status, when = device_states(bclient, home, deletion_id)[agent.device_id]
        assert status == "CONFIRMED"
        assert when is not None
        assert parse_time(when) == confirmed_at  # the server's time, not the agent's deleted_at
        fake_clock.advance(seconds=30)
        _, again = confirm(ws, instruction_id)  # a repeat: same reply, nothing changes
        assert (again["type"], again["payload"]) == (reply["type"], reply["payload"])
        assert device_states(bclient, home, deletion_id)[agent.device_id] == (status, when)
    with connect(bclient, agent) as ws:  # confirmed: never sent again
        assert ws.receive_json()["type"] == "hello"
        round_trip(ws, fake_clock)


def test_another_devices_or_an_unknown_instruction_is_not_found(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent, other = device(bclient, home), device(bclient, home)
    deletion_id = requested(bclient, home)
    theirs = instruction_of(db, deletion_id, other)
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        collect(ws, fake_clock)
        for instruction_id in (theirs, str(uuid.uuid4())):
            sent, reply = confirm(ws, instruction_id)
            assert reply["type"] == "error"
            assert reply["payload"]["code"] == "NOT_FOUND"
            assert reply["payload"]["in_reply_to"] == sent["id"]
            assert instruction_id not in str(reply)
        # Positive control: the device's own instruction is found and confirmed.
        own = instruction_of(db, deletion_id, agent)
        _, reply = confirm(ws, own)
        assert reply["payload"] == {"instruction_id": own, "status": "CONFIRMED"}
    states = device_states(bclient, home, deletion_id)
    assert states[agent.device_id][0] == "CONFIRMED"
    assert states[other.device_id][0] == "PENDING"  # untouched


def test_an_invalid_confirmation_is_refused_without_echo(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent = device(bclient, home)
    deletion_id = requested(bclient, home)
    own = instruction_of(db, deletion_id, agent)
    with connect(bclient, agent) as ws:
        assert ws.receive_json()["type"] == "hello"
        collect(ws, fake_clock)
        for payload in (
            {"instruction_id": own},  # deleted_at missing
            {"instruction_id": own, "deleted_at": "yesterday-ish"},
            {"instruction_id": own, "deleted_at": "2026-11-29T07:00:00Z", "extra": "x-secret"},
        ):
            sent = frame("deletion.confirm", payload)
            ws.send_json(sent)
            reply = ws.receive_json()
            assert (reply["type"], reply["payload"]["code"]) == ("error", "INVALID_MESSAGE")
            assert "yesterday-ish" not in str(reply)
            assert "x-secret" not in str(reply)
    assert device_states(bclient, home, deletion_id)[agent.device_id][0] == "DELIVERED"
