"""The 30-day revocation and the final purge of a deleted child (task T415; US8.10 - US8.13;
FR-079a, FR-124; research R-92).

- ``revoke_deleted_child_devices`` (hourly, lease): a ``DELETION_PENDING`` device whose ``CHILD``
  request is more than 30 days old becomes ``REVOKED`` (not at 29 days): household
  ``DEVICE_REVOKED`` with actor ``SYSTEM`` and origin ``job:revoke_deleted_child_devices``,
  security event ``DEVICE_REVOKED`` reason ``CHILD_DELETED``, its open instructions
  ``UNCONFIRMABLE``, its socket closed ``4403`` after commit; the agent then gets 403
  ``DEVICE_REVOKED``. One log entry with counts only.
- ``purge_deleted_children`` (hourly, lease): a deleted child's row is deleted once its ``CHILD``
  request completed and no device row of the child remains (they go with
  ``purge_removed_devices``, 90 days after revocation); the request and the tombstone stay. A
  child that still has a device row, or one that is not deleted, is kept.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ogk.platform.clock import FakeClock
from ogk.platform.logging import JsonFormatter
from tests._support.accounts import API
from tests.acceptance.test_q05_q07_policies import Agent
from tests.api.devices.conftest import Household, audit_entries, security_events
from tests.integration.activity.conftest import new_device
from tests.integration.privacy.test_child_deletion import (
    count,
    deleted,
    device_status,
    instruction_rows,
    kid,
    one,
    run_job,
)
from tests.ws.conftest import WS, beat_payload

__all__ = ["kid"]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-079a", "FR-124"),
]

REVOKE = "revoke_deleted_child_devices"
PURGE = "purge_deleted_children"


class Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def runs(self, job: str) -> list[dict[str, Any]]:
        lines = [JsonFormatter().format(r) for r in self.records]
        return [e for e in map(json.loads, lines) if e.get("job") == job]


@pytest.fixture
def logs() -> Iterator[Records]:
    handler = Records()
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def run(app: Any, job: str) -> None:
    assert app.state.container.jobs.run_once(job)


def refresh(client: TestClient, agent: Agent) -> Any:
    state = agent.state
    response = client.post(
        f"{API}/device/tokens/refresh",
        json={
            "device_id": agent.device_id,
            "refresh_token": state.refresh_token,
            "device_fingerprint": state.fingerprint,
        },
    )
    if response.status_code == 200:
        state.access_token = agent.access_token = response.json()["access_token"]
        state.refresh_token = response.json()["refresh_token"]
    return response


# ----------------------------------------------------------------------------- 30-day revocation
def test_a_pending_device_is_revoked_after_30_days_and_not_before(  # noqa: PLR0917
    business_app: Any,
    bclient: TestClient,
    kid: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    logs: Records,
) -> None:
    device = new_device(bclient, kid)
    request = deleted(bclient, kid)
    fake_clock.advance(days=29)
    run(business_app, REVOKE)
    assert device_status(db, device.device_id) == "DELETION_PENDING"
    assert refresh(bclient, device.agent).status_code == 200  # still in deletion-only mode

    fake_clock.advance(days=1, seconds=1)
    assert refresh(bclient, device.agent).status_code == 200  # the agent's last refresh
    run(business_app, REVOKE)
    assert device_status(db, device.device_id) == "REVOKED"
    assert instruction_rows(db, request["id"]) == {device.device_id: "UNCONFIRMABLE"}
    revoked = audit_entries(db, "DEVICE_REVOKED")[-1]
    assert (revoked["actor_type"], revoked["origin"], revoked["target_id"]) == (
        "SYSTEM",
        f"job:{REVOKE}",
        device.device_id,
    )
    assert revoked["source_ip_enc"] is None
    event = security_events(db, "DEVICE_REVOKED")[-1]
    assert (event["device_id"], event["reason_code"]) == (device.device_id, "CHILD_DELETED")
    beat = bclient.post(
        f"{API}/device/heartbeats",
        json=beat_payload(fake_clock),
        headers=device.agent.headers(),
    )
    assert (beat.status_code, beat.json()["error"]["code"]) == (403, "DEVICE_REVOKED")
    refused = refresh(bclient, device.agent)
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "DEVICE_REVOKED")

    run(business_app, REVOKE)  # nothing left to do: no second entry
    (entry,) = logs.runs(REVOKE)
    assert entry["details"] == {
        "actor": "SYSTEM",
        "origin": f"job:{REVOKE}",
        "run_at": fake_clock.now().isoformat(),
        "revoked_devices": 1,
    }
    text = json.dumps(entry)
    assert kid.child_id not in text
    assert device.device_id not in text


def test_a_confirmed_device_is_left_alone(
    business_app: Any, bclient: TestClient, kid: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    confirming = new_device(bclient, kid)
    silent = new_device(bclient, kid)
    deleted(bclient, kid)
    instruction = one(
        db,
        "SELECT i.id FROM device_deletion_instructions i JOIN data_deletion_requests r"
        " ON r.id = i.deletion_request_id WHERE i.device_id = ? AND r.scope = 'CHILD'",
        confirming.device_id,
    )[0]
    confirmed = bclient.post(
        f"{API}/device/deletion-instructions/{instruction}/confirmations",
        json={"deleted_at": "2026-11-29T07:00:00.000Z"},
        headers=confirming.agent.headers(),
    )
    assert confirmed.status_code == 200
    before = len(audit_entries(db, "DEVICE_REVOKED"))
    fake_clock.advance(days=31)
    run(business_app, REVOKE)
    assert device_status(db, silent.device_id) == "REVOKED"
    assert len(audit_entries(db, "DEVICE_REVOKED")) == before + 1  # the silent one only


def test_the_job_closes_the_socket_4403(
    business_app: Any, bclient: TestClient, kid: Household, fake_clock: FakeClock
) -> None:
    device = new_device(bclient, kid)
    deleted(bclient, kid)
    headers = {"Authorization": f"Bearer {device.agent.access_token}"}
    with bclient.websocket_connect(WS, headers=headers) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert ws.receive_json()["type"] == "deletion.instruction"
        fake_clock.advance(days=31)
        run(business_app, REVOKE)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 4403


# ----------------------------------------------------------------------------- final purge
def test_the_child_row_goes_once_no_device_row_remains(  # noqa: PLR0917
    business_app: Any,
    bclient: TestClient,
    kid: Household,
    home: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    device = new_device(bclient, kid)
    request = deleted(bclient, kid)
    run_job(business_app)  # the server data goes; the request completes
    fake_clock.advance(days=31)
    run(business_app, REVOKE)
    run(business_app, PURGE)
    children = "SELECT count(*) FROM children WHERE id = ?"
    assert count(db, children, kid.child_id) == 1  # its revoked device is still there

    # As purge_removed_devices does 90 days after revocation (the device's rows go with it).
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("DELETE FROM device_credentials WHERE device_id = ?", (device.device_id,))
    db.execute("DELETE FROM devices WHERE id = ?", (device.device_id,))
    fake_clock.advance(seconds=3600)
    run(business_app, PURGE)
    assert count(db, children, kid.child_id) == 0
    assert count(db, children, home.child_id) == 1  # never a child that is not deleted
    assert count(db, "SELECT count(*) FROM data_deletion_requests WHERE id = ?", request["id"]) == 1
    assert (
        count(db, "SELECT count(*) FROM deletion_tombstones WHERE child_id = ?", kid.child_id) == 1
    )
    assert len(audit_entries(db, "CHILD_DELETED")) == 1


def test_a_child_whose_server_deletion_is_unfinished_is_kept(
    business_app: Any, bclient: TestClient, kid: Household, db: sqlite3.Connection
) -> None:
    deleted(bclient, kid)  # no device; the privacy_deletions job has not run yet
    db.execute(
        "UPDATE data_deletion_requests SET server_status = 'IN_PROGRESS' WHERE child_id = ?",
        (kid.child_id,),
    )
    run(business_app, PURGE)
    assert count(db, "SELECT count(*) FROM children WHERE id = ?", kid.child_id) == 1
    # Positive control: once it completed, the child row goes.
    run_job(business_app)
    run(business_app, PURGE)
    assert count(db, "SELECT count(*) FROM children WHERE id = ?", kid.child_id) == 0


def test_the_purge_run_writes_one_log_entry_with_counts_only(
    business_app: Any, bclient: TestClient, kid: Household, fake_clock: FakeClock,
    logs: Records,
) -> None:  # fmt: skip
    deleted(bclient, kid)
    run_job(business_app)
    run(business_app, PURGE)
    run(business_app, PURGE)  # nothing to do: no entry
    (entry,) = logs.runs(PURGE)
    assert entry["details"] == {
        "actor": "SYSTEM",
        "origin": f"job:{PURGE}",
        "run_at": fake_clock.now().isoformat(),
        "purged_children": 1,
    }
    assert kid.child_id not in json.dumps(entry)
