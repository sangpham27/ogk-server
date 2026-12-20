"""Child-view tokens (tasks T085; FR-011, R-10, R-11; contract ``/device/child-view-tokens``).

- Only a device access token can obtain one: the agent service asks for it and hands it to the
  Tray UI over local IPC, so the device token never leaves the service.
- It lives 15 minutes and is stored only as a hash.
- Route families are isolated in both directions: a child-view token opens only ``/child-view/**``,
  and no other credential opens ``/child-view/**``.
- ``/child-view/me`` shows the child's own minimal profile and the current device.
- Revoking or removing the device ends child-view access at once.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.platform.web.timestamps import api_timestamp
from tests._support.accounts import API
from tests.api.conftest import schema_errors
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    enroll_new,
    refresh,
    remove,
    rename,
    revoke,
    rotated,
)

pytestmark = [pytest.mark.security, pytest.mark.req("FR-008", "FR-011", "FR-072")]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def issue(client: TestClient, access_token: str) -> Any:
    return client.post(f"{API}/device/child-view-tokens", headers=bearer(access_token))


def me(client: TestClient, token: str) -> Any:
    return client.get(f"{API}/child-view/me", headers=bearer(token))


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


@pytest.fixture
def child_view(bclient: TestClient, device: EnrolledDevice) -> str:
    response = issue(bclient, device.access_token)
    assert response.status_code == 201, response.text
    token: str = response.json()["token"]
    return token


def test_a_device_obtains_a_fifteen_minute_token(
    bclient: TestClient, device: EnrolledDevice, fake_clock: FakeClock
) -> None:
    response = issue(bclient, device.access_token)
    assert response.status_code == 201, response.text
    assert schema_errors(response.json(), "ChildViewToken") == []
    expected = fake_clock.now() + dt.timedelta(minutes=15)
    assert response.json()["expires_at"] == api_timestamp(expected)


def test_me_shows_the_childs_own_profile_and_device(
    bclient: TestClient, home: Household, device: EnrolledDevice, child_view: str
) -> None:
    assert rename(bclient, home, device.device_id, "Homework PC", 1).status_code == 200
    response = me(bclient, child_view)
    assert response.status_code == 200, response.text
    body = response.json()
    assert schema_errors(body, "ChildViewProfile") == []
    child = bclient.get(f"{API}/children/{home.child_id}", headers=home.session.headers()).json()
    assert body == {
        "child_id": home.child_id,
        "display_name": child["display_name"],
        "device_id": device.device_id,
        "device_name": "Homework PC",
        "time_zone": child["time_zone"],
    }


def test_the_token_expires_after_fifteen_minutes(
    bclient: TestClient, child_view: str, fake_clock: FakeClock, contract: Any
) -> None:
    fake_clock.advance(minutes=14, seconds=59)
    assert me(bclient, child_view).status_code == 200
    fake_clock.advance(seconds=1)  # expires_at is the first invalid instant
    contract.assert_error(me(bclient, child_view), 401, "UNAUTHENTICATED")


@pytest.mark.parametrize("credential", ["access", "refresh"])
def test_no_device_credential_opens_the_child_view(
    bclient: TestClient, device: EnrolledDevice, contract: Any, credential: str
) -> None:
    token = device.access_token if credential == "access" else device.refresh_token
    contract.assert_error(me(bclient, token), 401, "UNAUTHENTICATED")


def test_a_parent_session_neither_issues_nor_opens_the_child_view(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    issued = bclient.post(f"{API}/device/child-view-tokens", headers=home.session.headers())
    contract.assert_error(issued, 401, "UNAUTHENTICATED")
    contract.assert_error(
        bclient.get(f"{API}/child-view/me", headers=home.session.headers()), 401, "UNAUTHENTICATED"
    )


def test_a_child_view_token_opens_nothing_else(
    bclient: TestClient, device: EnrolledDevice, child_view: str, home: Household, contract: Any
) -> None:
    contract.assert_error(issue(bclient, child_view), 401, "UNAUTHENTICATED")  # not a device token
    contract.assert_error(
        bclient.get(f"{API}/children", headers=bearer(child_view)), 401, "UNAUTHENTICATED"
    )
    contract.assert_error(
        bclient.get(f"{API}/devices/{device.device_id}", headers=bearer(child_view)),
        401,
        "UNAUTHENTICATED",
    )
    as_refresh = refresh(bclient, device, token=child_view)
    contract.assert_error(as_refresh, 401, "REFRESH_INVALID")
    rotated(device, refresh(bclient, device))  # the device's own chain is untouched


@pytest.mark.parametrize("action", ["revoke", "remove"])
def test_revoking_the_device_ends_child_view_access(
    bclient: TestClient,
    home: Household,
    *,
    device: EnrolledDevice,
    child_view: str,
    contract: Any,
    action: str,
) -> None:
    change = revoke if action == "revoke" else remove
    assert change(bclient, home, device.device_id).status_code in (200, 204)
    contract.assert_error(me(bclient, child_view), 401, "UNAUTHENTICATED")
    contract.assert_error(issue(bclient, device.access_token), 403, "DEVICE_REVOKED")


def test_an_expired_device_token_cannot_obtain_one(
    bclient: TestClient, device: EnrolledDevice, fake_clock: FakeClock
) -> None:
    fake_clock.advance(minutes=15, seconds=1)
    response = issue(bclient, device.access_token)
    assert response.status_code == 401
    assert response.json()["error"]["code"] in ("TOKEN_EXPIRED", "UNAUTHENTICATED")


def test_only_a_hash_of_the_token_is_stored(
    business_app: Any, child_view: str, device: EnrolledDevice, migrated_db: Path
) -> None:
    with sqlite3.connect(migrated_db) as db:
        kinds = [
            r[0]
            for r in db.execute(
                "SELECT kind FROM device_credentials WHERE device_id = ?", (device.device_id,)
            )
        ]
    assert sorted(kinds) == ["ACCESS", "CHILD_VIEW", "REFRESH"]
    business_app.state.container.engine.dispose()
    assert child_view.encode() not in migrated_db.read_bytes()
