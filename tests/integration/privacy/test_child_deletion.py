"""Child deletion, data side (task T266; FR-079a, FR-130, FR-131, SC-035; research R-91, R-92).

- One transaction: ``children.deleted_at``, the erased profile (``display_name_enc`` = enc(""),
  ``AGE_6_11``, ``UTC``), a ``CHILD`` request with its tombstone (no start, end = now, the day
  cleared at once), ACTIVE devices → ``DELETION_PENDING`` with a ``PENDING`` instruction, REVOKED
  and REMOVED ones → ``UNCONFIRMABLE``, the devices' open commands deleted, one
  ``CHILD_DELETED`` record with identifiers only; a failure rolls all of it back.
- ``privacy_deletions`` then deletes all events, all usage (today's included), the remaining
  commands, the child policy and every device override (versions go with their policy:
  ``policy_versions_no_delete`` allows it), and the devices' derived policy state; policy audit,
  household records, security events and event sync records are kept; both audit chains verify.
- No byte of the database file or its WAL holds the child's original display name, time zone or
  age band once the job ran (SC-035).
- A ``CHILD`` confirmation revokes the device in the same transaction (household
  ``DEVICE_REVOKED``, actor ``DEVICE`` with the request's client address and no origin: the
  device's request caused it, so it is never ``SYSTEM``; security event ``DEVICE_REVOKED`` reason
  ``CHILD_DELETED`` with the same address; its other open instructions ``UNCONFIRMABLE``); over
  the WebSocket the socket closes ``4403`` after ``deletion.confirm.ok``. An earlier
  ``ACTIVITY`` instruction stays confirmable until then.
- The address is resolved like any REST request's, from the WebSocket handshake too: a client's
  own ``X-Forwarded-For`` is never used. Without an address the confirmation is refused (REST
  ``503 CLIENT_ADDRESS_UNAVAILABLE``, WebSocket ``error INTERNAL``) and nothing changes.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ogk.modules.audit.infrastructure.store import HOUSEHOLD_IP_AAD, SECURITY_IP_AAD
from ogk.platform.clock import FakeClock
from tests._support.accounts import API, create_child
from tests.acceptance.test_q05_q07_policies import Agent
from tests.api.commands.conftest import issue
from tests.api.devices.conftest import Household, audit_entries, remove, revoke, security_events
from tests.api.policies.conftest import content, no_address_client, publish_override
from tests.api.privacy.conftest import journal_lines, read_deletion, request_deletion
from tests.integration.activity.conftest import entries, ingest, new_device, outcomes
from tests.ws.conftest import WS, beat_payload, frame

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-079a", "FR-130", "FR-131", "SC-035"),
]

NAME = "Zebulon Quixotic"
ZONE = "Pacific/Chatham"  # used by no other child of these tests
BAND = "AGE_12_14"
DELETED_AT = "2026-11-29T07:00:00.000Z"


@pytest.fixture
def kid(bclient: TestClient, home: Household) -> Household:
    """A second child of the household, with values no other row holds."""
    created = create_child(bclient, home.session, display_name=NAME, age_band=BAND, time_zone=ZONE)
    assert created.status_code == 201, created.text
    return Household(home.session, created.json()["id"])


def delete_child(client: TestClient, household: Household) -> Any:
    return client.delete(
        f"{API}/children/{household.child_id}", headers=household.session.headers()
    )


def deleted(client: TestClient, household: Household) -> dict[str, Any]:
    response = delete_child(client, household)
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def run_job(app: Any) -> None:
    assert app.state.container.jobs.run_once("privacy_deletions")


ADDRESS = "testclient"  # the TestClient's peer; no proxy is trusted in the tests
SPOOFED = "203.0.113.9"


def decrypt(app: Any, value: bytes, aad: str) -> str:
    return str(app.state.container.business.cipher.decrypt_str(value, aad=aad))


def one(db: sqlite3.Connection, query: str, *args: Any) -> tuple[Any, ...]:
    row = db.execute(query, args).fetchone()
    assert row is not None, query
    return tuple(row)


def count(db: sqlite3.Connection, query: str, *args: Any) -> int:
    return int(db.execute(query, args).fetchone()[0])


def instruction_rows(db: sqlite3.Connection, deletion_id: str) -> dict[str, str]:
    rows = db.execute(
        "SELECT device_id, status FROM device_deletion_instructions WHERE deletion_request_id = ?",
        (deletion_id,),
    )
    return {str(d): str(s) for d, s in rows}


def device_status(db: sqlite3.Connection, device_id: str) -> str:
    return str(one(db, "SELECT status FROM devices WHERE id = ?", device_id)[0])


def beat(client: TestClient, agent: Agent, clock: FakeClock, used: int = 0) -> Any:
    return client.post(
        f"{API}/device/heartbeats",
        json=beat_payload(clock, used=used),
        headers=agent.headers(),
    )


def confirm(client: TestClient, agent: Agent, instruction_id: str) -> Any:
    return client.post(
        f"{API}/device/deletion-instructions/{instruction_id}/confirmations",
        json={"deleted_at": DELETED_AT},
        headers=agent.headers(),
    )


def child_instruction(db: sqlite3.Connection, device_id: str) -> str:
    return str(
        one(
            db,
            "SELECT i.id FROM device_deletion_instructions i JOIN data_deletion_requests r"
            " ON r.id = i.deletion_request_id WHERE i.device_id = ? AND r.scope = 'CHILD'",
            device_id,
        )[0]
    )


# ----------------------------------------------------------------------------- the transaction
def test_one_transaction_erases_the_child_and_instructs_its_devices(  # noqa: PLR0917
    business_app: Any,
    bclient: TestClient,
    kid: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    home: Household,
) -> None:
    active, revoked, removed = (new_device(bclient, kid) for _ in range(3))
    assert revoke(bclient, home, revoked.device_id).status_code == 200
    assert remove(bclient, home, removed.device_id).status_code in {200, 204}
    lock = issue(bclient, home.session, active.device_id, "LOCK")
    assert lock.status_code == 201, lock.text
    now = fake_clock.now()

    body = deleted(bclient, kid)

    assert body["child_id"] == kid.child_id
    assert (body["range_start"], body["range_end"], body["server_status"]) == (
        None,
        None,
        "IN_PROGRESS",
    )
    enc, band, zone, gone = one(
        db,
        "SELECT display_name_enc, age_band, time_zone, deleted_at FROM children WHERE id = ?",
        kid.child_id,
    )
    cipher = business_app.state.container.business.cipher
    assert cipher.decrypt(enc, aad="children.display_name") == b""
    assert (band, zone) == ("AGE_6_11", "UTC")
    assert gone is not None
    assert one(
        db,
        "SELECT scope, range_start, range_end, server_status FROM data_deletion_requests"
        " WHERE id = ?",
        body["id"],
    ) == ("CHILD", None, None, "IN_PROGRESS")
    start, end, cleared = one(
        db,
        "SELECT range_start, range_end, end_day_cleared_at FROM deletion_tombstones"
        " WHERE deletion_request_id = ?",
        body["id"],
    )
    assert start is None
    assert dt.datetime.fromisoformat(end.replace("Z", "+00:00")) == now
    assert cleared is not None
    assert device_status(db, active.device_id) == "DELETION_PENDING"
    assert device_status(db, revoked.device_id) == "REVOKED"
    assert device_status(db, removed.device_id) == "REMOVED"
    assert instruction_rows(db, body["id"]) == {
        active.device_id: "PENDING",
        revoked.device_id: "UNCONFIRMABLE",
        removed.device_id: "UNCONFIRMABLE",
    }
    assert count(db, "SELECT count(*) FROM remote_commands WHERE id = ?", lock.json()["id"]) == 0
    [record] = audit_entries(db, "CHILD_DELETED")
    assert (record["target_type"], record["target_id"]) == ("CHILD", kid.child_id)
    assert (record["previous_value"], record["new_value"]) == (None, None)
    assert [line["scope"] for line in journal_lines(business_app)] == ["CHILD"]


def test_a_failed_deletion_changes_nothing(
    business_app: Any,
    bclient: TestClient,
    kid: Household,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = new_device(bclient, kid)
    audit = business_app.state.container.business.audit

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the audit write failed")

    monkeypatch.setattr(audit, "record_household_change", fail)
    with TestClient(
        business_app, base_url="https://testserver", raise_server_exceptions=False
    ) as raw:
        assert delete_child(raw, kid).status_code == 500
    monkeypatch.undo()
    assert one(db, "SELECT deleted_at, age_band FROM children WHERE id = ?", kid.child_id) == (
        None,
        BAND,
    )
    assert device_status(db, device.device_id) == "ACTIVE"
    assert count(db, "SELECT count(*) FROM data_deletion_requests") == 0
    assert journal_lines(business_app) == []
    got = bclient.get(f"{API}/children/{kid.child_id}", headers=kid.session.headers())
    assert got.status_code == 200  # still there


# ----------------------------------------------------------------------------- the job
def test_the_job_deletes_the_childs_server_data_and_keeps_the_records(  # noqa: PLR0917
    business_app: Any,
    bclient: TestClient,
    kid: Household,
    home: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    device = new_device(bclient, kid)
    other = new_device(bclient, home)  # the household's other child keeps everything
    for d in (device, other):
        stored = ingest(business_app, d, entries(d.event(fake_clock)))
        assert outcomes(stored) == [("ACCEPTED", None)]
        assert beat(bclient, d.agent, fake_clock, used=600).status_code == 200
    assert publish_override(bclient, home, device.device_id, 0, content()).status_code == 201
    done = issue(bclient, home.session, device.device_id, "LOCK").json()["id"]
    acked = bclient.post(
        f"{API}/device/commands/{done}/acknowledgements", headers=device.agent.headers()
    )
    assert acked.status_code == 200, acked.text
    policies = count(
        db, "SELECT count(*) FROM policies WHERE child_id = ? OR device_id = ?",
        kid.child_id, device.device_id,
    )  # fmt: skip
    assert policies == 2  # the child policy and the device override
    kept = {
        table: count(db, f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed names
        for table in (
            "policy_audit_records",
            "household_audit_records",
            "security_events",
            "event_sync_records",
        )
    }

    body = deleted(bclient, kid)
    kept["household_audit_records"] += 1  # CHILD_DELETED
    run_job(business_app)

    assert read_deletion(bclient, kid.session, body["id"]).json()["server_status"] == "COMPLETED"
    assert count(db, "SELECT count(*) FROM activity_events WHERE child_id = ?", kid.child_id) == 0
    assert (
        count(db, "SELECT count(*) FROM device_daily_usage WHERE child_id = ?", kid.child_id) == 0
    )
    assert (
        count(db, "SELECT count(*) FROM remote_commands WHERE device_id = ?", device.device_id) == 0
    )
    assert count(
        db, "SELECT count(*) FROM policies WHERE child_id = ? OR device_id = ?",
        kid.child_id, device.device_id,
    ) == 0  # fmt: skip
    assert (
        count(
            db,
            "SELECT count(*) FROM policy_versions WHERE policy_id NOT IN (SELECT id FROM policies)",
        )
        == 0
    )
    assert (
        count(db, "SELECT count(*) FROM device_policy_state WHERE device_id = ?", device.device_id)
        == 0
    )
    for table, before in kept.items():
        assert count(db, f"SELECT count(*) FROM {table}") == before, table  # noqa: S608
    # The other child's data is untouched.
    assert count(db, "SELECT count(*) FROM activity_events WHERE child_id = ?", home.child_id) == 1
    assert (
        count(db, "SELECT count(*) FROM device_daily_usage WHERE child_id = ?", home.child_id) == 1
    )
    audit = business_app.state.container.business.audit
    factory = business_app.state.container.uow
    reports = factory.run(
        lambda u: (audit.verify_household_chains(u), audit.verify_policy_chains(u)), write=False
    )
    assert [r.breaks for r in reports] == [0, 0]


def test_no_byte_of_the_database_holds_the_childs_profile(
    business_app: Any, bclient: TestClient, kid: Household, db: sqlite3.Connection
) -> None:
    new_device(bclient, kid)
    deleted(bclient, kid)
    run_job(business_app)
    path = Path(db.execute("PRAGMA database_list").fetchone()[2])
    for file in (path, path.with_name(path.name + "-wal")):
        if not file.exists():
            continue
        data = file.read_bytes()
        # The schema names every age band in a CHECK constraint: that text is not the child's.
        for (sql,) in db.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"):
            data = data.replace(sql.encode(), b"")
        for value in (NAME, ZONE, BAND):
            assert value.encode() not in data, (file.name, value)


# ----------------------------------------------------------------------------- confirmation
def test_a_child_confirmation_revokes_the_device_and_closes_its_other_instructions(  # noqa: PLR0917
    business_app: Any,
    bclient: TestClient,
    kid: Household,
    home: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    device = new_device(bclient, kid)
    earlier = request_deletion(bclient, home.session, kid.child_id).json()["id"]
    deleted(bclient, kid)
    instruction = child_instruction(db, device.device_id)
    response = confirm(bclient, device.agent, instruction)
    assert (response.status_code, response.json()) == (
        200,
        {"instruction_id": instruction, "status": "CONFIRMED"},
    )
    assert device_status(db, device.device_id) == "REVOKED"
    assert instruction_rows(db, earlier) == {device.device_id: "UNCONFIRMABLE"}
    revoked = audit_entries(db, "DEVICE_REVOKED")[-1]
    assert (
        revoked["actor_type"],
        revoked["actor_device_id"],
        revoked["origin"],
        revoked["target_id"],
    ) == ("DEVICE", device.device_id, None, device.device_id)
    assert decrypt(business_app, revoked["source_ip_enc"], HOUSEHOLD_IP_AAD) == ADDRESS
    event = security_events(db, "DEVICE_REVOKED")[-1]
    assert (event["device_id"], event["reason_code"]) == (device.device_id, "CHILD_DELETED")
    assert decrypt(business_app, event["source_ip_enc"], SECURITY_IP_AAD) == ADDRESS
    assert (
        count(
            db,
            "SELECT count(*) FROM device_credentials WHERE device_id = ? AND revoked_at IS NULL",
            device.device_id,
        )
        == 0
    )
    refused = beat(bclient, device.agent, fake_clock)
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "DEVICE_REVOKED")


def test_an_earlier_activity_instruction_stays_confirmable(
    bclient: TestClient, kid: Household, home: Household, db: sqlite3.Connection
) -> None:
    device = new_device(bclient, kid)
    earlier = request_deletion(bclient, home.session, kid.child_id).json()["id"]
    deleted(bclient, kid)
    activity = next(
        str(r[0])
        for r in db.execute(
            "SELECT id FROM device_deletion_instructions WHERE deletion_request_id = ?",
            (earlier,),
        )
    )
    response = confirm(bclient, device.agent, activity)
    assert response.json() == {"instruction_id": activity, "status": "CONFIRMED"}
    assert device_status(db, device.device_id) == "DELETION_PENDING"  # not revoked by it
    assert read_deletion(bclient, home.session, earlier).status_code == 200


def test_over_the_socket_the_child_confirmation_is_answered_then_closed_4403(
    business_app: Any, bclient: TestClient, kid: Household, db: sqlite3.Connection
) -> None:
    device = new_device(bclient, kid)
    deleted(bclient, kid)
    # The client's own X-Forwarded-For is not trusted: the handshake's peer is the address.
    headers = {
        "Authorization": f"Bearer {device.agent.access_token}",
        "X-Forwarded-For": SPOOFED,
    }
    with bclient.websocket_connect(WS, headers=headers) as ws:
        assert ws.receive_json()["type"] == "hello"
        delivered = ws.receive_json()
        assert delivered["type"] == "deletion.instruction"
        assert delivered["payload"]["scope"] == "CHILD"
        assert delivered["payload"]["range_start"] is None
        instruction = delivered["payload"]["instruction_id"]
        ws.send_json(
            frame("deletion.confirm", {"instruction_id": instruction, "deleted_at": DELETED_AT})
        )
        reply = ws.receive_json()
        assert reply["type"] == "deletion.confirm.ok"
        assert reply["payload"] == {"instruction_id": instruction, "status": "CONFIRMED"}
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 4403
    assert device_status(db, device.device_id) == "REVOKED"
    revoked = audit_entries(db, "DEVICE_REVOKED")[-1]
    assert revoked["actor_type"] == "DEVICE"
    assert decrypt(business_app, revoked["source_ip_enc"], HOUSEHOLD_IP_AAD) == ADDRESS
    event = security_events(db, "DEVICE_REVOKED")[-1]
    assert decrypt(business_app, event["source_ip_enc"], SECURITY_IP_AAD) == ADDRESS


def test_over_rest_a_confirmation_without_an_address_is_refused_and_changes_nothing(
    business_app: Any, bclient: TestClient, kid: Household, db: sqlite3.Connection
) -> None:
    device = new_device(bclient, kid)
    deleted(bclient, kid)
    instruction = child_instruction(db, device.device_id)
    with no_address_client(business_app) as raw:
        refused = confirm(raw, device.agent, instruction)
    assert (refused.status_code, refused.json()["error"]["code"]) == (
        503,
        "CLIENT_ADDRESS_UNAVAILABLE",
    )
    assert device_status(db, device.device_id) == "DELETION_PENDING"
    assert audit_entries(db, "DEVICE_REVOKED") == []
    status = one(db, "SELECT status FROM device_deletion_instructions WHERE id = ?", instruction)[0]
    assert status in {"PENDING", "DELIVERED"}
    # Positive control: with an address the same confirmation goes through.
    assert confirm(bclient, device.agent, instruction).status_code == 200
    assert device_status(db, device.device_id) == "REVOKED"


def test_over_the_socket_a_confirmation_without_an_address_is_refused_and_changes_nothing(
    business_app: Any, kid: Household, bclient: TestClient, db: sqlite3.Connection
) -> None:
    device = new_device(bclient, kid)
    deleted(bclient, kid)

    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        await business_app({**scope, "client": None}, receive, send)

    headers = {"Authorization": f"Bearer {device.agent.access_token}"}
    with TestClient(no_peer).websocket_connect(WS, headers=headers) as ws:
        assert ws.receive_json()["type"] == "hello"
        instruction = ws.receive_json()["payload"]["instruction_id"]
        sent = frame("deletion.confirm", {"instruction_id": instruction, "deleted_at": DELETED_AT})
        ws.send_json(sent)
        reply = ws.receive_json()
        assert (reply["type"], reply["payload"]["code"]) == ("error", "INTERNAL")
        assert reply["payload"]["in_reply_to"] == sent["id"]
    assert device_status(db, device.device_id) == "DELETION_PENDING"
    assert audit_entries(db, "DEVICE_REVOKED") == []


def test_the_request_stays_readable_by_its_id(bclient: TestClient, kid: Household) -> None:
    new_device(bclient, kid)
    body = deleted(bclient, kid)
    followed = read_deletion(bclient, kid.session, body["id"])
    assert followed.status_code == 200, followed.text
    assert followed.json()["child_id"] == kid.child_id
    assert all(uuid.UUID(d["device_id"]) for d in followed.json()["devices"])
