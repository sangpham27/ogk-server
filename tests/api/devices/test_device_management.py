"""Device management contract tests (tasks T080; FR-021, FR-022, FR-022a; US2.15 - US2.19).

A parent views, renames (with ``version``), revokes, and removes their own devices. Another
household's device answers exactly like a missing one (404). Revoking refuses every credential at
once; removing also withdraws consent and hides the device from the default list. Each change is
a household audit entry by the parent, with device names only as ``"[changed]"``.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.shared.domain.errors import PermissionDenied
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    audit_entries,
    credential_rows,
    device_status,
    enroll_new,
    get_device,
    list_devices,
    refresh,
    remove,
    rename,
    revoke,
)
from tests.conftest import START

pytestmark = [pytest.mark.api, pytest.mark.req("FR-021", "FR-022", "FR-022a")]
STAMP = START.strftime("%Y-%m-%dT%H:%M:%S.000Z")


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


# --------------------------------------------------------------------- get
def test_a_parent_sees_their_device(
    bclient: TestClient, home: Household, device: EnrolledDevice, contract: Any
) -> None:
    body = contract.assert_matches(get_device(bclient, home, device.device_id), "Device", 200)
    assert body["id"] == device.device_id
    assert body["child_id"] == home.child_id
    assert body["name"] == "Study PC"
    assert body["status"] == "ACTIVE"
    assert body["agent_version"] == "1.0.0"
    assert body["os_version"] == "Windows 11 23H2"
    assert body["enrolled_at"] == STAMP
    assert body["consent"] == {"given_at": STAMP, "text_version": "v1"}
    assert body["version"] == 1
    # No heartbeat has arrived yet: offline and stale, nothing reported (FR-045 - FR-047).
    assert body["connectivity"]["online"] is False
    assert body["connectivity"]["stale"] is True
    assert body["connectivity"]["last_heartbeat_at"] is None
    assert body["connectivity"]["reported_state"] is None


# --------------------------------------------------------------------- rename
def test_a_rename_needs_the_current_version(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    body = contract.assert_matches(
        rename(bclient, home, device.device_id, "  Living room  ", 1), "Device", 200
    )
    assert (body["name"], body["version"]) == ("Living room", 2)

    contract.assert_error(
        rename(bclient, home, device.device_id, "Stale", 1), 409, "VERSION_CONFLICT"
    )
    assert get_device(bclient, home, device.device_id).json()["name"] == "Living room"
    (entry,) = audit_entries(db, "DEVICE_RENAMED")
    assert entry["actor_type"] == "PARENT"
    assert entry["actor_user_id"] == str(home.session.user_id)
    assert entry["source_ip_enc"] is not None
    assert json.loads(entry["previous_value"]) == {"name": "[changed]"}
    assert json.loads(entry["new_value"]) == {"name": "[changed]"}
    assert "Living room" not in (entry["previous_value"] + entry["new_value"])


@pytest.mark.parametrize("name", ["", "   ", "x" * 65])
def test_a_rename_needs_a_name_of_1_to_64_characters(
    bclient: TestClient, home: Household, device: EnrolledDevice, name: str
) -> None:
    assert rename(bclient, home, device.device_id, name, 1).status_code == 422
    assert get_device(bclient, home, device.device_id).json()["version"] == 1


# --------------------------------------------------------------------- revoke
def test_revoking_refuses_every_credential_at_once(
    business_app: Any,
    *,
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    body = contract.assert_matches(revoke(bclient, home, device.device_id), "Device", 200)
    assert (body["status"], body["version"]) == ("REVOKED", 2)

    assert all(r["revoked_at"] is not None for r in credential_rows(db, device.device_id))
    contract.assert_error(refresh(bclient, device), 403, "DEVICE_REVOKED")
    with pytest.raises(PermissionDenied) as refused:  # the access token has not expired
        business_app.state.container.business.devices.authenticate.execute(device.access_token)
    assert refused.value.code == "DEVICE_REVOKED"
    (entry,) = audit_entries(db, "DEVICE_REVOKED")
    assert (entry["actor_type"], entry["actor_user_id"]) == ("PARENT", str(home.session.user_id))
    assert json.loads(entry["previous_value"]) == {"status": "ACTIVE"}
    assert json.loads(entry["new_value"]) == {"status": "REVOKED"}


# --------------------------------------------------------------------- remove
def test_removing_revokes_withdraws_consent_and_hides_the_device(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    response = remove(bclient, home, device.device_id)
    assert response.status_code == 204, response.text
    assert response.content == b""

    assert device_status(db, device.device_id) == "REMOVED"
    assert all(r["revoked_at"] is not None for r in credential_rows(db, device.device_id))
    contract.assert_error(refresh(bclient, device), 403, "DEVICE_REVOKED")
    (entry,) = audit_entries(db, "DEVICE_REMOVED")
    assert (entry["actor_type"], entry["actor_user_id"]) == ("PARENT", str(home.session.user_id))
    assert json.loads(entry["previous_value"]) == {"status": "ACTIVE"}
    assert json.loads(entry["new_value"]) == {"status": "REMOVED", "consent": "WITHDRAWN"}
    assert list_devices(bclient, home).json() == []
    # Still viewable, with its consent record, for the parent's own reference.
    assert get_device(bclient, home, device.device_id).json()["status"] == "REMOVED"


# --------------------------------------------------------------------- isolation
@pytest.mark.parametrize("action", ["get", "rename", "revoke", "remove", "list"])
def test_another_households_device_looks_missing(
    bclient: TestClient,
    *,
    home: Household,
    neighbour: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
    action: str,
) -> None:
    def call(target: str, owner_child: str) -> Any:
        if action == "get":
            return get_device(bclient, neighbour, target)
        if action == "rename":
            return rename(bclient, neighbour, target, "Mine now", 1)
        if action == "revoke":
            return revoke(bclient, neighbour, target)
        if action == "remove":
            return remove(bclient, neighbour, target)
        return list_devices(bclient, neighbour, child_id=owner_child)

    foreign = call(device.device_id, home.child_id)
    missing = call(str(uuid.uuid4()), str(uuid.uuid4()))
    contract.assert_error(foreign, 404, "NOT_FOUND")
    contract.assert_error(missing, 404, "NOT_FOUND")
    assert foreign.json()["error"]["message"] == missing.json()["error"]["message"]
    assert device_status(db, device.device_id) == "ACTIVE"
    assert get_device(bclient, home, device.device_id).json()["name"] == "Study PC"
    assert audit_entries(db, "DEVICE_RENAMED") == []


@pytest.mark.parametrize("action", ["rename", "revoke", "remove"])
def test_without_a_client_address_nothing_changes(
    business_app: Any,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    action: str,
) -> None:
    """The change could not be audited with its source address: 503, nothing written (R-14)."""

    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await business_app(scope, receive, send)

    no_address = TestClient(no_peer, base_url="https://testserver", raise_server_exceptions=False)
    if action == "rename":
        response = rename(no_address, home, device.device_id, "Renamed", 1)
    elif action == "revoke":
        response = revoke(no_address, home, device.device_id)
    else:
        response = remove(no_address, home, device.device_id)
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "CLIENT_ADDRESS_UNAVAILABLE"
    assert device_status(db, device.device_id) == "ACTIVE"
    assert all(r["revoked_at"] is None for r in credential_rows(db, device.device_id))
