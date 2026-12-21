"""``POST /child-requests/{request_id}/approve`` and ``/reject`` (task T203; FR-064a, FR-065,
FR-066, FR-073a, FR-134; Contract Pack v1.8.0 ``approveChildRequest``, ``rejectChildRequest``;
research R-100; analysis H2, M1, M2).

- 200 with the ``ChildRequest``; approving ``ADDITIONAL_TIME`` returns its ``grant_command`` and
  the agent receives exactly one 15-minute grant; approving ``BLOCKED_SITE`` changes no policy;
- the optional note (rule-reason rules) is stored and shown to the child; empty, 201 characters
  or outside the Basic Multilingual Plane → 422 and nothing changes;
- a second decision → 409 ``REQUEST_ALREADY_RESOLVED``; live at ``30 d - 1 s``, 409
  ``REQUEST_EXPIRED`` at ``30 d`` and ``30 d + 1 s``;
- ``ADDITIONAL_TIME`` from a revoked or removed device → 409 ``TARGET_DEVICE_INACTIVE``, the
  request still pending, no command and no record; it can then be rejected. ``BLOCKED_SITE``
  from a revoked device → 200 with no command;
- no client address → 503, nothing changes; another household's or a deleted child's request
  → 404 (the owner's positive control); an administrator → 403; the CSRF token is required;
- one ``CHILD_REQUEST_APPROVED`` / ``CHILD_REQUEST_REJECTED`` record (the parent, the client
  address, target the child, ``{request_id, type, command_id}``, no note, no domain), plus
  ``COMMAND_ISSUED`` for a grant.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API, Session
from tests.acceptance.test_q05_q07_policies import heartbeat
from tests.acceptance.test_q13_q19_privacy import delete_child
from tests.acceptance.test_q15_requests import (
    agent_with_view,
    child_list,
    decide,
    get_request,
    submitted,
)
from tests.api.child_requests.conftest import insert_request
from tests.api.conftest import Contract
from tests.api.devices.conftest import Household, audit_entries, remove, revoke

pytestmark = [
    pytest.mark.api,
    pytest.mark.req("FR-064a", "FR-065", "FR-066", "FR-073a", "FR-134"),
]

DAY_30 = dt.timedelta(days=30)
SECOND = dt.timedelta(seconds=1)
DECISIONS = {"approve": "APPROVED", "reject": "REJECTED"}


def commands_of(db: sqlite3.Connection, device_id: str) -> int:
    query = "SELECT count(*) FROM remote_commands WHERE device_id = ?"
    return int(db.execute(query, (device_id,)).fetchone()[0])


def stored_status(db: sqlite3.Connection, request_id: str) -> str:
    row = db.execute("SELECT status FROM child_requests WHERE id = ?", (request_id,)).fetchone()
    return str(row[0])


def decision_records(db: sqlite3.Connection) -> int:
    query = (
        "SELECT count(*) FROM household_audit_records"
        " WHERE action IN ('CHILD_REQUEST_APPROVED', 'CHILD_REQUEST_REJECTED')"
    )
    return int(db.execute(query).fetchone()[0])


# ----------------------------------------------------------------------------- approving time
def test_approving_extra_time_grants_15_minutes_to_the_device_once(
    bclient: TestClient, home: Household, db: sqlite3.Connection, fake_clock: FakeClock,
    contract: type[Contract],
) -> None:  # fmt: skip
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    response = decide(bclient, home, request["id"], "approve")
    body = contract.assert_matches(response, "ChildRequest", 200)
    assert (body["status"], body["decision_note"]) == ("APPROVED", None)
    assert dt.datetime.fromisoformat(body["decided_at"]) == fake_clock.now()
    grant = body["grant_command"]
    assert grant is not None
    assert grant["status"] == "PENDING"
    delivered = heartbeat(bclient, agent, fake_clock).json()["commands"]
    assert [(c["command_id"], c["type"], c["grant_minutes"]) for c in delivered] == [
        (grant["command_id"], "GRANT_EXTRA_TIME", 15)
    ]
    assert commands_of(db, agent.device_id) == 1
    shown = get_request(bclient, home, request["id"]).json()
    assert shown["grant_command"]["command_id"] == grant["command_id"]
    command = bclient.get(f"{API}/commands/{grant['command_id']}", headers=home.session.headers())
    assert (command.json()["origin"], command.json()["child_request_id"]) == (
        "CHILD_REQUEST", request["id"],
    )  # fmt: skip


def test_the_decision_and_the_grant_are_audited(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    _, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    body = decide(bclient, home, request["id"], "approve", note="Homework first").json()
    (record,) = audit_entries(db, "CHILD_REQUEST_APPROVED")
    assert (record["actor_type"], record["actor_user_id"]) == ("PARENT", str(home.session.user_id))
    assert (record["target_type"], record["target_id"]) == ("CHILD", home.child_id)
    assert record["source_ip_enc"] is not None
    assert record["previous_value"] is None
    assert json.loads(record["new_value"]) == {
        "request_id": request["id"],
        "type": "ADDITIONAL_TIME",
        "command_id": body["grant_command"]["command_id"],
    }  # no note, no domain
    (issued,) = audit_entries(db, "COMMAND_ISSUED")
    assert json.loads(issued["new_value"])["command_id"] == body["grant_command"]["command_id"]


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_website_report_decision_changes_no_policy(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract],
    *, decision: str,
) -> None:  # fmt: skip
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "BLOCKED_SITE", domain="m.youtube.com")
    versions = db.execute("SELECT count(*) FROM policy_versions").fetchone()[0]
    response = decide(bclient, home, request["id"], decision)
    body = contract.assert_matches(response, "ChildRequest", 200)
    assert (body["status"], body["domain"], body["grant_command"]) == (
        DECISIONS[decision], "youtube.com", None,
    )  # fmt: skip
    assert db.execute("SELECT count(*) FROM policy_versions").fetchone()[0] == versions
    assert commands_of(db, agent.device_id) == 0
    (record,) = audit_entries(db, f"CHILD_REQUEST_{DECISIONS[decision]}")
    assert json.loads(record["new_value"]) == {
        "request_id": request["id"], "type": "BLOCKED_SITE", "command_id": None,
    }  # fmt: skip


def test_rejecting_extra_time_issues_no_command(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract]
) -> None:
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    body = contract.assert_matches(
        decide(bclient, home, request["id"], "reject"), "ChildRequest", 200
    )
    assert (body["status"], body["grant_command"]) == ("REJECTED", None)
    assert commands_of(db, agent.device_id) == 0
    assert len(audit_entries(db, "CHILD_REQUEST_REJECTED")) == 1


# ----------------------------------------------------------------------------- the note
def test_the_note_is_shown_to_the_child_and_an_omitted_note_is_null(
    bclient: TestClient, home: Household
) -> None:
    _, child = agent_with_view(bclient, home)
    noted = submitted(bclient, child, "ADDITIONAL_TIME")
    plain = submitted(bclient, child, "BLOCKED_SITE", domain="youtube.com")
    assert decide(bclient, home, noted["id"], "reject", note="Café time").status_code == 200
    response = bclient.post(
        f"{API}/child-requests/{plain['id']}/reject", headers=home.session.headers()
    )  # no body at all
    assert response.status_code == 200, response.text
    shown = {i["id"]: i["decision_note"] for i in child_list(bclient, child).json()["items"]}
    assert shown == {noted["id"]: "Café time", plain["id"]: None}


@pytest.mark.parametrize("note", ["", "x" * 201, "\U0001f600"])
def test_a_note_outside_the_rules_is_refused_and_nothing_changes(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract],
    *, note: str,
) -> None:  # fmt: skip
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    response = decide(bclient, home, request["id"], "approve", note=note)
    contract.assert_error(response, 422, "VALIDATION_FAILED")
    assert [d["field"].rsplit(".", 1)[-1] for d in response.json()["error"]["details"]] == ["note"]
    assert stored_status(db, request["id"]) == "PENDING"
    assert (commands_of(db, agent.device_id), decision_records(db)) == (0, 0)
    assert decide(bclient, home, request["id"], "approve", note="ok").status_code == 200


# ----------------------------------------------------------------------------- once, in time
@pytest.mark.parametrize("first", ["approve", "reject"])
@pytest.mark.parametrize("second", ["approve", "reject"])
def test_a_second_decision_is_refused(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract],
    *, first: str, second: str,
) -> None:  # fmt: skip
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    assert decide(bclient, home, request["id"], first).status_code == 200
    commands = commands_of(db, agent.device_id)
    contract.assert_error(
        decide(bclient, home, request["id"], second), 409, "REQUEST_ALREADY_RESOLVED"
    )
    assert stored_status(db, request["id"]) == DECISIONS[first]
    assert (commands_of(db, agent.device_id), decision_records(db)) == (commands, 1)


@pytest.mark.parametrize(("age", "live"), [(DAY_30 - SECOND, True), (DAY_30, False),
                                           (DAY_30 + SECOND, False)])  # fmt: skip
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_request_can_be_decided_while_younger_than_30_days(
    bclient: TestClient, home: Household, db: sqlite3.Connection, fake_clock: FakeClock,
    contract: type[Contract], *, age: dt.timedelta, decision: str, live: bool,
) -> None:  # fmt: skip
    agent, _ = agent_with_view(bclient, home)
    request_id = insert_request(db, child_id=home.child_id, device_id=agent.device_id,
                                created_at=fake_clock.now() - age)  # fmt: skip
    response = decide(bclient, home, request_id, decision)
    if live:
        assert (
            contract.assert_matches(response, "ChildRequest", 200)["status"]
            == (DECISIONS[decision])
        )
    else:
        contract.assert_error(response, 409, "REQUEST_EXPIRED")
        assert stored_status(db, request_id) == "PENDING"  # the job expires it, not a decision
        assert (commands_of(db, agent.device_id), decision_records(db)) == (0, 0)


# ----------------------------------------------------------------------------- the device
@pytest.mark.parametrize("change", ["revoke", "remove"])
def test_extra_time_for_an_inactive_device_is_refused_and_can_be_rejected(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract],
    *, change: str,
) -> None:  # fmt: skip
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    action = revoke if change == "revoke" else remove
    assert action(bclient, home, agent.device_id).status_code in (200, 204)
    contract.assert_error(
        decide(bclient, home, request["id"], "approve"), 409, "TARGET_DEVICE_INACTIVE"
    )
    assert stored_status(db, request["id"]) == "PENDING"
    assert (commands_of(db, agent.device_id), decision_records(db)) == (0, 0)
    assert audit_entries(db, "COMMAND_ISSUED") == []
    rejected = decide(bclient, home, request["id"], "reject")
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "REJECTED"


def test_a_website_report_from_a_revoked_device_can_be_approved(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract]
) -> None:
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "BLOCKED_SITE", domain="youtube.com")
    assert revoke(bclient, home, agent.device_id).status_code == 200
    body = contract.assert_matches(
        decide(bclient, home, request["id"], "approve"), "ChildRequest", 200
    )
    assert (body["status"], body["grant_command"]) == ("APPROVED", None)
    assert commands_of(db, agent.device_id) == 0


# ----------------------------------------------------------------------------- refusals
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_without_a_client_address_nothing_changes(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection,
    contract: type[Contract], *, decision: str,
) -> None:  # fmt: skip
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")

    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await business_app(scope, receive, send)

    no_address = TestClient(no_peer, base_url="https://testserver", raise_server_exceptions=False)
    contract.assert_error(
        decide(no_address, home, request["id"], decision), 503, "CLIENT_ADDRESS_UNAVAILABLE"
    )
    assert stored_status(db, request["id"]) == "PENDING"
    assert (commands_of(db, agent.device_id), decision_records(db)) == (0, 0)
    assert decide(bclient, home, request["id"], decision).status_code == 200  # positive control


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_another_households_request_is_not_found(
    bclient: TestClient, home: Household, neighbour: Household, db: sqlite3.Connection,
    contract: type[Contract], *, decision: str,
) -> None:  # fmt: skip
    _, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    contract.assert_error(decide(bclient, neighbour, request["id"], decision), 404, "NOT_FOUND")
    assert stored_status(db, request["id"]) == "PENDING"
    assert decide(bclient, home, request["id"], decision).status_code == 200  # the owner


def test_a_deleted_childs_request_is_not_found(
    bclient: TestClient, home: Household, contract: type[Contract]
) -> None:
    _, child = agent_with_view(bclient, home)
    first = submitted(bclient, child, "BLOCKED_SITE", domain="youtube.com")
    second = submitted(bclient, child, "BLOCKED_SITE", domain="example.com")
    assert decide(bclient, home, first["id"], "approve").status_code == 200  # positive control
    assert delete_child(bclient, home).status_code == 202
    contract.assert_error(decide(bclient, home, second["id"], "approve"), 404, "NOT_FOUND")


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_an_administrator_and_a_missing_csrf_token_are_refused(
    bclient: TestClient, home: Household, admin: Session, db: sqlite3.Connection,
    contract: type[Contract], *, decision: str,
) -> None:  # fmt: skip
    _, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    url = f"{API}/child-requests/{request['id']}/{decision}"
    contract.assert_error(bclient.post(url, json={}, headers=admin.headers()), 403,
                          "ROLE_NOT_PERMITTED")  # fmt: skip
    contract.assert_error(
        bclient.post(url, json={}, headers=home.session.headers(csrf=False)), 403, "CSRF_FAILED"
    )
    assert stored_status(db, request["id"]) == "PENDING"
    assert bclient.post(url, json={}, headers=home.session.headers()).status_code == 200


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_an_application_report_decision_changes_no_policy(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract],
    *, decision: str,
) -> None:  # fmt: skip
    """Contract Pack v1.10.0: deciding ``BLOCKED_APP`` records the decision only, like a website."""
    agent, child = agent_with_view(bclient, home)
    response = bclient.post(
        f"{API}/child-view/requests", json={"type": "BLOCKED_APP", "executable": "scratch.exe"},
        headers=child,
    )  # fmt: skip
    request = response.json()
    versions = db.execute("SELECT count(*) FROM policy_versions").fetchone()[0]
    body = contract.assert_matches(
        decide(bclient, home, request["id"], decision), "ChildRequest", 200
    )
    assert (body["status"], body["executable"], body["grant_command"]) == (
        DECISIONS[decision], "scratch.exe", None,
    )  # fmt: skip
    assert db.execute("SELECT count(*) FROM policy_versions").fetchone()[0] == versions
    assert commands_of(db, agent.device_id) == 0
    (record,) = audit_entries(db, f"CHILD_REQUEST_{DECISIONS[decision]}")
    assert json.loads(record["new_value"]) == {
        "request_id": request["id"], "type": "BLOCKED_APP", "command_id": None,
    }  # fmt: skip
