"""Child deletion over HTTP and the device protocol (task T266; US8.10 - US8.14; FR-079a,
FR-130, FR-131; research R-92; Contract Pack v1.7.0 ``deleteChild``).

- ``DELETE /children/{child_id}``: ``202`` with the ``DeletionRequest``; a repeat, another
  household and every route about the deleted child are 404 (each with a positive control on a
  child that still exists); an admin is 403; without a client address 503 and nothing changes.
- A ``DELETION_PENDING`` device is in deletion-only mode: its REST and WebSocket heartbeats are
  served (usage ignored), its ``CHILD`` instruction is delivered and confirmable, it never
  receives ``policy.updated`` or ``command.deliver``, and other socket messages get the
  protocol's existing errors. Policy, events, command results and child-view tokens stay 403
  ``DEVICE_DELETION_PENDING`` (unmarked regressions, seeding the status directly).
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API, Session, create_child
from tests.api.devices.conftest import Household, admin, db, home, neighbour
from tests.api.policies.conftest import bearer, content, error_code, no_address_client, publish
from tests.api.privacy.conftest import list_deletions, request_deletion
from tests.integration.activity.conftest import new_device
from tests.ws.conftest import WS, beat_payload, frame

__all__ = ["admin", "db", "home", "neighbour"]

pytestmark = [pytest.mark.req("FR-079a", "FR-130", "FR-131")]


@pytest.fixture
def kid(bclient: TestClient, home: Household) -> Household:
    created = create_child(bclient, home.session, display_name="Second")
    assert created.status_code == 201, created.text
    return Household(home.session, created.json()["id"])


def delete_child(client: TestClient, session: Session, child_id: str) -> Any:
    return client.delete(f"{API}/children/{child_id}", headers=session.headers())


def child_get_routes(app: Any) -> list[str]:
    """Every registered parent GET route naming a child (``{child_id}`` and nothing else)."""
    paths = set()
    for context in iter_route_contexts(app.routes):
        path = context.path.removeprefix(API)
        if (
            isinstance(context.original_route, APIRoute)
            and "GET" in (context.methods or ())
            and path.startswith("/children/{child_id}")
            and path.count("{") == 1
        ):
            paths.add(path)
    return sorted(paths)


# ----------------------------------------------------------------------------- the route
def test_the_owner_deletes_the_child_once_and_others_are_refused(  # noqa: PLR0917
    business_app: Any,
    bclient: TestClient,
    kid: Household,
    neighbour: Household,
    admin: Session,
    db: sqlite3.Connection,
) -> None:
    assert delete_child(bclient, neighbour.session, kid.child_id).status_code == 404
    refused = delete_child(bclient, admin, kid.child_id)
    assert (refused.status_code, error_code(refused)) == (403, "ROLE_NOT_PERMITTED")
    with no_address_client(business_app) as raw:
        unavailable = delete_child(raw, kid.session, kid.child_id)
    assert (unavailable.status_code, error_code(unavailable)) == (503, "CLIENT_ADDRESS_UNAVAILABLE")
    assert (
        db.execute("SELECT deleted_at FROM children WHERE id = ?", (kid.child_id,)).fetchone()[0]
        is None
    )
    # Positive control: the owner's deletion is accepted, once.
    accepted = delete_child(bclient, kid.session, kid.child_id)
    assert accepted.status_code == 202, accepted.text
    assert set(accepted.json()) >= {"id", "child_id", "server_status", "devices", "created_at"}
    again = delete_child(bclient, kid.session, kid.child_id)
    assert (again.status_code, error_code(again)) == (404, "NOT_FOUND")


def test_every_route_about_the_deleted_child_is_404(
    business_app: Any, bclient: TestClient, kid: Household, home: Household
) -> None:
    routes = child_get_routes(business_app)
    assert "/children/{child_id}" in routes
    assert "/children/{child_id}/activity-deletions" in routes
    headers = kid.session.headers()

    def get(child_id: str, path: str) -> Any:
        return bclient.get(API + path.replace("{child_id}", child_id), headers=headers)

    assert delete_child(bclient, kid.session, kid.child_id).status_code == 202
    for path in routes:
        assert get(kid.child_id, path).status_code == 404, path
        assert get(home.child_id, path).status_code != 404, path  # positive control
    writes = [
        bclient.patch(f"{API}/children/{kid.child_id}", json={"version": 1}, headers=headers),
        bclient.post(
            f"{API}/children/{kid.child_id}/enrollment-codes",
            json={"consent_acknowledged": True, "consent_text_version": "v1"},
            headers=headers,
        ),
        publish(bclient, kid, 1, content()),
        request_deletion(bclient, kid.session, kid.child_id),
    ]
    assert [w.status_code for w in writes] == [404, 404, 404, 404]
    # Positive control on the household's other child.
    assert request_deletion(bclient, home.session, home.child_id).status_code == 202
    assert list_deletions(bclient, home.session, home.child_id).status_code == 200
    assert list_deletions(bclient, kid.session, kid.child_id).status_code == 404
    listed = bclient.get(f"{API}/children", headers=headers).json()["items"]
    assert [c["id"] for c in listed] == [home.child_id]


# ----------------------------------------------------------------------------- deletion-only mode
def test_a_deletion_pending_devices_rest_heartbeat_lists_only_its_instruction(
    bclient: TestClient, kid: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    device = new_device(bclient, kid)
    assert delete_child(bclient, kid.session, kid.child_id).status_code == 202
    response = bclient.post(
        f"{API}/device/heartbeats",
        json=beat_payload(fake_clock, used=1200),
        headers=device.agent.headers(),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["commands"], body["sync_required"]) == ([], False)
    assert [i["scope"] for i in body["deletion_instructions"]] == ["CHILD"]
    usage = db.execute(
        "SELECT count(*) FROM device_daily_usage WHERE device_id = ?", (device.device_id,)
    ).fetchone()[0]
    assert usage == 0  # usage ignored


def test_a_deletion_pending_device_is_served_over_the_socket_in_deletion_only_mode(
    bclient: TestClient, kid: Household, fake_clock: FakeClock
) -> None:
    device = new_device(bclient, kid)
    assert delete_child(bclient, kid.session, kid.child_id).status_code == 202
    headers = {"Authorization": f"Bearer {device.agent.access_token}"}
    with bclient.websocket_connect(WS, headers=headers) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert ws.receive_json()["type"] == "deletion.instruction"
        sent = frame("heartbeat", beat_payload(fake_clock))
        ws.send_json(sent)
        ack = ws.receive_json()  # nothing else was queued: no command, no policy push
        assert (ack["type"], ack["payload"]["sync_required"]) == ("heartbeat.ack", False)
        for kind, payload, code in (
            ("command.ack", {"command_id": str(uuid.uuid4()), "seq": 1}, "NOT_FOUND"),
            ("policy.sync", {}, "UNKNOWN_TYPE"),
        ):
            sent = frame(kind, payload)
            ws.send_json(sent)
            reply = ws.receive_json()
            assert (reply["type"], reply["payload"]["code"]) == ("error", code)
            assert reply["payload"]["in_reply_to"] == sent["id"]


# ----------------------------------------------------------------------------- regressions
def test_a_deletion_pending_device_is_refused_everything_else(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device = new_device(bclient, home)
    token = device.agent.access_token
    # Positive control: the same calls are served while the device is ACTIVE.
    assert bclient.get(f"{API}/device/policy", headers=bearer(token)).status_code == 200
    db.execute("UPDATE devices SET status = 'DELETION_PENDING' WHERE id = ?", (device.device_id,))
    calls = [
        bclient.get(f"{API}/device/policy", headers=bearer(token)),
        bclient.post(
            f"{API}/device/event-batches",
            json={"batch_id": str(uuid.uuid4()), "events": []},
            headers=bearer(token),
        ),
        bclient.post(
            f"{API}/device/commands/{uuid.uuid4()}/results",
            json={"outcome": "EXECUTED", "executed_at": "2026-11-29T07:00:00.000Z"},
            headers=bearer(token),
        ),
        bclient.post(f"{API}/device/child-view-tokens", headers=bearer(token)),
    ]
    assert [(c.status_code, error_code(c)) for c in calls] == [(403, "DEVICE_DELETION_PENDING")] * 4
