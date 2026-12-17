"""Deletion instructions over REST (task T414; FR-080, FR-081, FR-128; research R-91;
agent-sync-protocol §6, §8; Contract Pack v1.7.0 ``DeletionConfirmation``).

- The REST heartbeat's ``deletion_instructions`` lists every open instruction of the device
  (``PENDING`` ones become ``DELIVERED`` in the heartbeat's transaction) until it is confirmed or
  closed. With no instruction the list stays empty (tests/api/device/test_heartbeat.py, unchanged).
- ``deviceConfirmDeletion`` answers ``200 {instruction_id, status}``: ``CONFIRMED`` with the
  server's time, the same reply for a repeat, ``UNCONFIRMABLE`` (nothing changed) for an
  instruction already closed; another device's or an unknown instruction is 404.
- Revoking or removing a device closes its open instructions ``UNCONFIRMABLE`` in the same
  transaction (T192); a revoke that rolls back closes nothing.
- The parent's deletion view shows each device's status.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.api.device.test_device_policy import Device, enrolled
from tests.api.devices.conftest import Household, remove, revoke
from tests.api.privacy.conftest import read_deletion, request_deletion
from tests.ws.conftest import beat_payload, parse_time

pytestmark = [pytest.mark.api, pytest.mark.req("FR-080", "FR-081", "FR-128")]

INSTRUCTION_KEYS = {
    "instruction_id",
    "deletion_request_id",
    "child_id",
    "scope",
    "range_start",
    "range_end",
}
DELETED_AT = "2026-11-29T07:00:00.000Z"


def requested(client: TestClient, home: Household) -> str:
    response = request_deletion(client, home.session, home.child_id)
    assert response.status_code == 202, response.text
    deletion_id: str = response.json()["id"]
    return deletion_id


def instruction_of(db: sqlite3.Connection, deletion_id: str, device: Device) -> str:
    row = db.execute(
        "SELECT id FROM device_deletion_instructions"
        " WHERE deletion_request_id = ? AND device_id = ?",
        (deletion_id, device.device_id),
    ).fetchone()
    return str(row[0])


def states(
    client: TestClient, home: Household, deletion_id: str
) -> dict[str, tuple[str, str | None]]:
    body = read_deletion(client, home.session, deletion_id).json()
    return {d["device_id"]: (d["status"], d["confirmed_at"]) for d in body["devices"]}


def heartbeat(client: TestClient, device: Device, clock: FakeClock) -> list[dict[str, Any]]:
    response = client.post(
        f"{API}/device/heartbeats", json=beat_payload(clock), headers=device.headers()
    )
    assert response.status_code == 200, response.text
    listed: list[dict[str, Any]] = response.json()["deletion_instructions"]
    return listed


def confirm(
    client: TestClient, device: Device, instruction_id: str, body: dict[str, Any] | None = None
) -> Any:
    return client.post(
        f"{API}/device/deletion-instructions/{instruction_id}/confirmations",
        json={"deleted_at": DELETED_AT} if body is None else body,
        headers=device.headers(),
    )


# ----------------------------------------------------------------------------- heartbeat
def test_the_heartbeat_lists_open_instructions_until_they_are_confirmed(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    device = enrolled(bclient, home)
    deletion_id = requested(bclient, home)
    instruction_id = instruction_of(db, deletion_id, device)
    assert states(bclient, home, deletion_id)[device.device_id] == ("PENDING", None)
    [listed] = heartbeat(bclient, device, fake_clock)
    assert set(listed) == INSTRUCTION_KEYS
    assert (listed["instruction_id"], listed["deletion_request_id"]) == (
        instruction_id,
        deletion_id,
    )
    assert (listed["child_id"], listed["scope"], listed["range_start"]) == (
        home.child_id,
        "ACTIVITY",
        None,
    )
    tombstone_end = db.execute("SELECT range_end FROM deletion_tombstones").fetchone()[0]
    assert parse_time(listed["range_end"]) == parse_time(tombstone_end)
    assert states(bclient, home, deletion_id)[device.device_id] == ("DELIVERED", None)
    # A lost response never loses one: listed again until confirmed.
    assert [i["instruction_id"] for i in heartbeat(bclient, device, fake_clock)] == [instruction_id]
    assert confirm(bclient, device, instruction_id).status_code == 200
    assert heartbeat(bclient, device, fake_clock) == []


# ----------------------------------------------------------------------------- confirmation
def test_a_confirmation_answers_the_status_and_a_repeat_the_same(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    device = enrolled(bclient, home)
    deletion_id = requested(bclient, home)
    instruction_id = instruction_of(db, deletion_id, device)
    fake_clock.advance(seconds=45)
    confirmed_at = fake_clock.now()
    first = confirm(bclient, device, instruction_id)
    assert first.status_code == 200, first.text
    assert first.json() == {"instruction_id": instruction_id, "status": "CONFIRMED"}
    status, when = states(bclient, home, deletion_id)[device.device_id]
    assert status == "CONFIRMED"
    assert when is not None
    assert parse_time(when) == confirmed_at  # the server's time, not deleted_at
    fake_clock.advance(seconds=45)
    again = confirm(bclient, device, instruction_id)
    assert (again.status_code, again.json()) == (200, first.json())
    assert states(bclient, home, deletion_id)[device.device_id] == (status, when)


def test_another_devices_or_an_unknown_instruction_is_404(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device, other = enrolled(bclient, home), enrolled(bclient, home)
    deletion_id = requested(bclient, home)
    for instruction_id in (instruction_of(db, deletion_id, other), str(uuid.uuid4())):
        response = confirm(bclient, device, instruction_id)
        assert response.status_code == 404, response.text
        assert response.json()["error"]["code"] == "NOT_FOUND"
    # Positive control: the device's own instruction is found.
    own = instruction_of(db, deletion_id, device)
    assert confirm(bclient, device, own).json() == {"instruction_id": own, "status": "CONFIRMED"}
    assert states(bclient, home, deletion_id)[other.device_id][0] == "PENDING"


def test_an_instruction_already_closed_answers_unconfirmable_and_stays_closed(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device = enrolled(bclient, home)
    deletion_id = requested(bclient, home)
    instruction_id = instruction_of(db, deletion_id, device)
    closed_at = "2026-11-29T07:30:00.000000Z"
    db.execute(
        "UPDATE device_deletion_instructions SET status = 'UNCONFIRMABLE', closed_at = ? "
        "WHERE id = ?",
        (closed_at, instruction_id),
    )
    response = confirm(bclient, device, instruction_id)
    assert (response.status_code, response.json()) == (
        200,
        {"instruction_id": instruction_id, "status": "UNCONFIRMABLE"},
    )
    row = db.execute(
        "SELECT status, confirmed_at, closed_at FROM device_deletion_instructions WHERE id = ?",
        (instruction_id,),
    ).fetchone()
    assert tuple(row) == ("UNCONFIRMABLE", None, closed_at)


@pytest.mark.parametrize(
    "body",
    [{}, {"deleted_at": "not a time"}, {"deleted_at": DELETED_AT, "extra": 1}],
    ids=["missing", "invalid", "unknown-field"],
)
def test_an_invalid_body_is_422_and_changes_nothing(
    bclient: TestClient, home: Household, db: sqlite3.Connection, body: dict[str, Any]
) -> None:
    device = enrolled(bclient, home)
    deletion_id = requested(bclient, home)
    response = confirm(bclient, device, instruction_of(db, deletion_id, device), body)
    assert response.status_code == 422, response.text
    assert states(bclient, home, deletion_id)[device.device_id] == ("PENDING", None)


# ----------------------------------------------------------------------------- deactivation
@pytest.mark.parametrize("deactivate", [revoke, remove], ids=["revoke", "remove"])
def test_deactivating_a_device_closes_its_open_instructions(
    bclient: TestClient, home: Household, db: sqlite3.Connection, deactivate: Any
) -> None:
    device, other = enrolled(bclient, home), enrolled(bclient, home)
    deletion_id = requested(bclient, home)
    response = deactivate(bclient, home, device.device_id)
    assert response.status_code in {200, 204}, response.text
    row = db.execute(
        "SELECT status, closed_at FROM device_deletion_instructions WHERE id = ?",
        (instruction_of(db, deletion_id, device),),
    ).fetchone()
    assert row[0] == "UNCONFIRMABLE"
    assert row[1] is not None
    view = states(bclient, home, deletion_id)
    assert view[device.device_id] == ("UNCONFIRMABLE", None)
    assert view[other.device_id] == ("PENDING", None)  # only the deactivated device's


def test_a_revoke_that_rolls_back_closes_no_instruction(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = enrolled(bclient, home)
    deletion_id = requested(bclient, home)

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the audit write failed")

    devices = business_app.state.container.business.devices
    monkeypatch.setattr(devices.ctx.audit, "record_household_change", fail)
    with TestClient(
        business_app, base_url="https://testserver", raise_server_exceptions=False
    ) as raw:
        assert revoke(raw, home, device.device_id).status_code == 500
    monkeypatch.undo()
    assert states(bclient, home, deletion_id)[device.device_id] == ("PENDING", None)
