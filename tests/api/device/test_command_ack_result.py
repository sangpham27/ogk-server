"""The agent acknowledges a command and reports its result (tasks T156, T374; FR-059, FR-060,
FR-062, FR-120; research R-72, R-73; Contract Pack v1.5.0 ``deviceAckCommand``,
``deviceCommandResult``).

``PENDING`` or ``DELIVERED`` → ``ACKNOWLEDGED``; a result moves an open command to ``EXECUTED`` or
``FAILED`` with ``completed_at``. Repeats answer the current status and change nothing; a result
for a terminal command is a no-op. A result for an ``EXPIRED`` command (stored, or due) answers
``EXPIRED`` and records one ``LATE_COMMAND_RESULT`` security event (device id and reason code
only). Another device's command, or an unknown one, is 404.
"""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.api.commands.conftest import issue
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    enroll_new,
    revoke,
    security_events,
)
from tests.conftest import START

pytestmark = [
    pytest.mark.api,
    pytest.mark.req("FR-059", "FR-060", "FR-062", "FR-120", "FR-124"),
]

ISO = "%Y-%m-%dT%H:%M:%S.000Z"
EXECUTED = {"outcome": "EXECUTED", "executed_at": START.strftime(ISO)}


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


def bearer(device: EnrolledDevice) -> dict[str, str]:
    return {"Authorization": f"Bearer {device.access_token}"}


def ack(client: TestClient, device: EnrolledDevice, command_id: str) -> Any:
    return client.post(
        f"{API}/device/commands/{command_id}/acknowledgements", headers=bearer(device)
    )


def result(client: TestClient, device: EnrolledDevice, command_id: str, body: Any) -> Any:
    return client.post(
        f"{API}/device/commands/{command_id}/results", json=body, headers=bearer(device)
    )


def failed(code: str | None) -> dict[str, Any]:
    return {"outcome": "FAILED", "executed_at": START.strftime(ISO), "failure_code": code}


def row(db: sqlite3.Connection, command_id: str) -> sqlite3.Row:
    db.row_factory = sqlite3.Row
    found: sqlite3.Row = db.execute(
        "SELECT * FROM remote_commands WHERE id = ?", (command_id,)
    ).fetchone()
    return found


@pytest.fixture
def lock(bclient: TestClient, home: Household, device: EnrolledDevice) -> str:
    response = issue(bclient, home.session, device.device_id, "LOCK")
    assert response.status_code == 201, response.text
    command_id: str = response.json()["id"]
    return command_id


def status_body(command_id: str, status: str) -> dict[str, str]:
    return {"command_id": command_id, "status": status}


# ----------------------------------------------------------------------------- acknowledgements
@pytest.mark.parametrize("seen", ["PENDING", "DELIVERED"])
def test_an_ack_moves_an_open_command_to_acknowledged_once(
    bclient: TestClient,
    device: EnrolledDevice,
    *,
    lock: str,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    contract: Any,
    seen: str,
) -> None:
    if seen == "DELIVERED":
        db.execute(
            "UPDATE remote_commands SET status = 'DELIVERED', delivered_at = created_at"
            " WHERE id = ?",
            (lock,),
        )
    fake_clock.advance(seconds=3)
    body = contract.assert_matches(ack(bclient, device, lock), "CommandStatusResponse", 200)
    assert body == status_body(lock, "ACKNOWLEDGED")
    acknowledged_at = row(db, lock)["acknowledged_at"]
    assert acknowledged_at is not None
    fake_clock.advance(seconds=3)
    assert ack(bclient, device, lock).json() == status_body(lock, "ACKNOWLEDGED")
    assert row(db, lock)["acknowledged_at"] == acknowledged_at  # the repeat changed nothing


def test_an_ack_for_a_terminal_command_answers_its_status(
    bclient: TestClient, home: Household, device: EnrolledDevice, lock: str
) -> None:
    issue(bclient, home.session, device.device_id, "UNLOCK")  # supersedes the LOCK
    assert ack(bclient, device, lock).json() == status_body(lock, "SUPERSEDED")


# ----------------------------------------------------------------------------- results
def test_an_executed_result_completes_the_command(
    bclient: TestClient,
    device: EnrolledDevice,
    *,
    lock: str,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    contract: Any,
) -> None:
    ack(bclient, device, lock)
    fake_clock.advance(seconds=2)
    body = contract.assert_matches(
        result(bclient, device, lock, EXECUTED), "CommandStatusResponse", 200
    )
    assert body == status_body(lock, "EXECUTED")
    stored = row(db, lock)
    assert stored["completed_at"] == (START + dt.timedelta(seconds=2)).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ"
    )
    assert stored["failure_code"] is None
    # a repeat, or a different result afterwards, changes nothing
    assert result(bclient, device, lock, failed("ENFORCEMENT_ERROR")).json() == status_body(
        lock, "EXECUTED"
    )
    assert row(db, lock)["status"] == "EXECUTED"


@pytest.mark.parametrize(
    "code", ["EXPIRED_ON_DEVICE", "SUPERSEDED_ON_DEVICE", "ENFORCEMENT_ERROR", "NOT_APPLICABLE"]
)
def test_a_failed_result_keeps_its_code(
    bclient: TestClient, device: EnrolledDevice, lock: str, db: sqlite3.Connection, code: str
) -> None:
    assert result(bclient, device, lock, failed(code)).json() == status_body(lock, "FAILED")
    assert (row(db, lock)["status"], row(db, lock)["failure_code"]) == ("FAILED", code)


def test_a_result_before_the_ack_is_applied(
    bclient: TestClient, device: EnrolledDevice, lock: str, db: sqlite3.Connection
) -> None:
    assert result(bclient, device, lock, EXECUTED).json() == status_body(lock, "EXECUTED")
    assert row(db, lock)["acknowledged_at"] is None


def test_a_result_for_a_superseded_command_is_a_no_op(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    lock: str,
    db: sqlite3.Connection,
) -> None:
    issue(bclient, home.session, device.device_id, "UNLOCK")
    assert result(bclient, device, lock, EXECUTED).json() == status_body(lock, "SUPERSEDED")
    assert row(db, lock)["status"] == "SUPERSEDED"
    assert security_events(db, "LATE_COMMAND_RESULT") == []


# ----------------------------------------------------------------------------- late results
def test_a_result_for_a_due_command_answers_expired_and_is_a_security_event(
    bclient: TestClient,
    device: EnrolledDevice,
    lock: str,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    fake_clock.advance(minutes=10)  # expires_at has passed; no job has run
    assert result(bclient, device, lock, EXECUTED).json() == status_body(lock, "EXPIRED")
    stored = row(db, lock)
    assert (stored["status"], stored["closed_origin"]) == ("EXPIRED", "EXPIRY")
    (event,) = security_events(db, "LATE_COMMAND_RESULT")
    assert event["device_id"] == device.device_id
    assert event["user_id"] is None
    assert event["reason_code"] == "COMMAND_EXPIRED"


def test_a_result_for_a_stored_expired_command_changes_nothing(
    bclient: TestClient, device: EnrolledDevice, lock: str, db: sqlite3.Connection
) -> None:
    db.execute(
        "UPDATE remote_commands SET status = 'EXPIRED', closed_origin = 'EXPIRY',"
        " completed_at = created_at WHERE id = ?",
        (lock,),
    )
    before = tuple(row(db, lock))
    assert result(bclient, device, lock, failed("EXPIRED_ON_DEVICE")).json() == status_body(
        lock, "EXPIRED"
    )
    assert tuple(row(db, lock)) == before
    assert len(security_events(db, "LATE_COMMAND_RESULT")) == 1


# ----------------------------------------------------------------------------- refusals
@pytest.mark.parametrize(
    "body",
    [
        {"outcome": "FAILED", "executed_at": START.strftime(ISO)},
        failed(None),
        {**EXECUTED, "failure_code": "ENFORCEMENT_ERROR"},
        failed("THE_AGENT_SAYS_SECRET_TEXT"),
        {**EXECUTED, "note": "SECRET_TEXT"},
        {"outcome": "DONE", "executed_at": START.strftime(ISO)},
        {"outcome": "EXECUTED"},
    ],
)
def test_an_invalid_result_is_refused_without_echo_or_log(
    bclient: TestClient,
    device: EnrolledDevice,
    *,
    lock: str,
    db: sqlite3.Connection,
    contract: Any,
    caplog: pytest.LogCaptureFixture,
    body: dict[str, Any],
) -> None:
    with caplog.at_level(logging.DEBUG):
        refused = result(bclient, device, lock, body)
    contract.assert_error(refused, 422, "VALIDATION_FAILED")
    assert "SECRET_TEXT" not in refused.text
    assert "SECRET_TEXT" not in caplog.text
    assert row(db, lock)["status"] == "PENDING"


def test_another_devices_or_an_unknown_command_is_not_found(
    bclient: TestClient,
    home: Household,
    *,
    neighbour: Household,
    device: EnrolledDevice,
    lock: str,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    sibling = enroll_new(bclient, home, fingerprint="fp-0123456789abcdef-other-pc")
    stranger = enroll_new(bclient, neighbour, fingerprint="fp-0123456789abcdef-neighbour")
    for other in (sibling, stranger):
        contract.assert_error(ack(bclient, other, lock), 404, "NOT_FOUND")
        contract.assert_error(result(bclient, other, lock, EXECUTED), 404, "NOT_FOUND")
    contract.assert_error(ack(bclient, device, str(uuid.uuid4())), 404, "NOT_FOUND")
    assert row(db, lock)["status"] == "PENDING"
    assert ack(bclient, device, lock).json() == status_body(lock, "ACKNOWLEDGED")  # its own device


def test_a_missing_or_revoked_credential_is_refused(
    bclient: TestClient, home: Household, device: EnrolledDevice, lock: str, contract: Any
) -> None:
    anonymous = bclient.post(f"{API}/device/commands/{lock}/acknowledgements")
    contract.assert_error(anonymous, 401, "UNAUTHENTICATED")
    assert revoke(bclient, home, device.device_id).status_code == 200
    contract.assert_error(ack(bclient, device, lock), 403, "DEVICE_REVOKED")
    contract.assert_error(result(bclient, device, lock, EXECUTED), 403, "DEVICE_REVOKED")
