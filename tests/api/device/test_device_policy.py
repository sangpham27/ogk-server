"""``GET /device/policy``: the signed effective policy of the calling device (task T100; US3.10,
US3.12; FR-044; R-42; agent-sync-protocol §5).

- The envelope (``SignedPolicy``) carries the canonical document bytes and an Ed25519 signature
  that verifies with the public key the device received at enrollment, under the same key id.
  The document names the device and its child, and its revision is the envelope's.
- ``ETag: "rev-<n>"``; ``If-None-Match`` with the current tag (or ``*``, or a weak copy of it) is
  304 with the same ETag and no body. A publish raises the revision, so the old tag gets 200.
- The document is compiled once per revision: fetching again returns the same bytes, even later.
- Access: only a device access token (a parent session or a child-view token is 401); an expired
  token is 401 ``TOKEN_EXPIRED`` before anything else, even for a revoked device; a REVOKED or
  REMOVED device is 403 ``DEVICE_REVOKED``. The token alone names the device: no parameter
  reaches another child's or household's policy. Fetching writes no audit record.
- A signing-key rotation raises the revision of a device whose document was signed with the old
  key, so the ETag always changes when the bytes do.
"""

from __future__ import annotations

import base64
import json
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ogk.modules.policies.domain.canonical import canonical_json
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.platform.security.keys_cli import generate_dev_keys
from ogk.platform.security.signing import verify_signature
from tests._support.accounts import API, create_child
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    enroll,
    new_code,
    remove,
    revoke,
)
from tests.api.policies.conftest import (
    bearer,
    child_view_headers,
    content,
    count,
    publish,
    publish_override,
    remove_override,
)

pytestmark = [pytest.mark.api, pytest.mark.req("FR-044")]

POLICY = f"{API}/device/policy"


class Device:
    """An enrolled device and what it pinned at enrollment."""

    def __init__(self, body: dict[str, Any]) -> None:
        self.device_id: str = body["device_id"]
        self.child_id: str = body["child_id"]
        self.access_token: str = body["access_token"]
        self.refresh_token: str = body["refresh_token"]
        self.key_id: str = body["signing_key_id"]
        self.public_key = base64.b64decode(body["policy_signing_public_key"])

    def headers(self, **extra: str) -> dict[str, str]:
        return {**bearer(self.access_token), **extra}


def enrolled(client: TestClient, household: Household) -> Device:
    response = enroll(client, new_code(client, household), fingerprint=f"fp-{uuid.uuid4().hex}")
    assert response.status_code == 201, response.text
    return Device(response.json())


def fetch(client: TestClient, device: Device, **extra: str) -> Any:
    return client.get(POLICY, headers=device.headers(**extra))


def opened(response: Any, public_key: bytes, key_id: str) -> dict[str, Any]:
    """The verified document of a 200 answer."""
    assert response.status_code == 200, response.text
    envelope = response.json()
    assert envelope["signing_key_id"] == key_id
    data = base64.b64decode(envelope["document"])
    assert verify_signature(public_key, base64.b64decode(envelope["signature"]), data)
    document: dict[str, Any] = json.loads(data)
    assert canonical_json(document) == data  # the bytes are canonical (R-17)
    assert document["effective_revision"] == envelope["effective_revision"]
    assert response.headers["ETag"] == f'"rev-{envelope["effective_revision"]}"'
    return document


# ----------------------------------------------------------------------------- delivery
def test_the_document_verifies_with_the_key_pinned_at_enrollment(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    device = enrolled(bclient, home)
    response = fetch(bclient, device)
    contract.assert_matches(response, "SignedPolicy", 200)
    document = opened(response, device.public_key, device.key_id)
    assert (document["device_id"], document["child_id"]) == (device.device_id, home.child_id)
    assert document["schema"] == "ogk.policy/1"
    assert document["effective_revision"] == 1
    assert (document["source"]["scope"], document["source"]["version"]) == ("CHILD", 1)
    assert document["screen_time"]["weekday_quota_min"] == 120  # the default profile (R-41)
    assert {e["value"] for e in document["exemptions"]} >= {"emergency.example"}
    assert "offline_mode" not in document  # FR-096


def test_if_none_match_is_304_without_a_body_until_a_publish_changes_the_document(
    bclient: TestClient, home: Household
) -> None:
    device = enrolled(bclient, home)
    first = fetch(bclient, device)
    tag = first.headers["ETag"]
    assert tag == '"rev-1"'
    for sent in (tag, "*", f"W/{tag}", f'"rev-0", {tag}'):
        unchanged = fetch(bclient, device, **{"If-None-Match": sent})
        assert unchanged.status_code == 304, sent
        assert unchanged.content == b""
        assert unchanged.headers["ETag"] == tag
    assert fetch(bclient, device, **{"If-None-Match": '"rev-7"'}).status_code == 200

    assert publish(bclient, home, 1, content(weekday_quota_min=45)).status_code == 201
    changed = fetch(bclient, device, **{"If-None-Match": tag})
    document = opened(changed, device.public_key, device.key_id)
    assert changed.headers["ETag"] == '"rev-2"'
    assert document["screen_time"]["weekday_quota_min"] == 45
    assert document["source"]["version"] == 2
    assert changed.json()["document"] != first.json()["document"]


def test_the_document_is_compiled_once_per_revision(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    first = fetch(bclient, device).json()
    fake_clock.advance(minutes=5)
    again = fetch(bclient, device).json()
    assert again == first  # same bytes, same issued_at, same signature


def test_an_override_governs_its_device_and_its_removal_raises_the_revision(
    bclient: TestClient, home: Household
) -> None:
    device, other = enrolled(bclient, home), enrolled(bclient, home)
    created = publish_override(bclient, home, device.device_id, 0, content(weekday_quota_min=9))
    assert created.status_code == 201, created.text
    document = opened(fetch(bclient, device), device.public_key, device.key_id)
    assert (document["source"]["scope"], document["effective_revision"]) == ("DEVICE", 2)
    assert document["screen_time"]["weekday_quota_min"] == 9
    sibling = opened(fetch(bclient, other), other.public_key, other.key_id)
    assert (sibling["source"]["scope"], sibling["effective_revision"]) == ("CHILD", 1)

    assert remove_override(bclient, home, device.device_id).status_code == 204
    back = opened(fetch(bclient, device), device.public_key, device.key_id)
    assert (back["source"]["scope"], back["effective_revision"]) == ("CHILD", 3)


# ----------------------------------------------------------------------------- access
def test_only_a_device_token_is_accepted(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    device = enrolled(bclient, home)
    child = child_view_headers(
        bclient, EnrolledDevice(device.device_id, device.access_token, device.refresh_token)
    )
    for headers in (home.session.headers(), child, {}):
        contract.assert_error(bclient.get(POLICY, headers=headers), 401, "UNAUTHENTICATED")
    query = bclient.get(POLICY, params={"access_token": device.access_token})
    contract.assert_error(query, 401, "UNAUTHENTICATED")


def test_a_revoked_or_removed_device_is_403_and_an_expired_token_is_401_first(
    bclient: TestClient, home: Household, fake_clock: FakeClock, contract: Any
) -> None:
    revoked, removed = enrolled(bclient, home), enrolled(bclient, home)
    assert fetch(bclient, revoked).status_code == 200
    assert revoke(bclient, home, revoked.device_id).status_code == 200
    contract.assert_error(fetch(bclient, revoked), 403, "DEVICE_REVOKED")
    assert revoke(bclient, home, removed.device_id).status_code == 200
    assert remove(bclient, home, removed.device_id).status_code == 204
    contract.assert_error(fetch(bclient, removed), 403, "DEVICE_REVOKED")

    fake_clock.advance(minutes=16)  # access tokens live 15 minutes (R-10)
    contract.assert_error(fetch(bclient, revoked), 401, "TOKEN_EXPIRED")


def test_a_device_only_ever_receives_its_own_childs_policy(
    bclient: TestClient, home: Household, neighbour: Household, db: sqlite3.Connection
) -> None:
    second = create_child(bclient, home.session, display_name="Sibling")
    assert second.status_code == 201
    sibling = Household(home.session, second.json()["id"])
    assert publish(bclient, sibling, 1, content(weekday_quota_min=11)).status_code == 201
    assert publish(bclient, neighbour, 1, content(weekday_quota_min=22)).status_code == 201
    mine, theirs, next_door = (
        enrolled(bclient, home),
        enrolled(bclient, sibling),
        enrolled(bclient, neighbour),
    )
    records = count(db, "policy_audit_records")

    for device, child_id, quota in (
        (mine, home.child_id, 120),
        (theirs, sibling.child_id, 11),
        (next_door, neighbour.child_id, 22),
    ):
        for params in ({}, {"device_id": next_door.device_id, "child_id": sibling.child_id}):
            response = bclient.get(POLICY, params=params, headers=device.headers())
            document = opened(response, device.public_key, device.key_id)
            assert (document["device_id"], document["child_id"]) == (device.device_id, child_id)
            assert document["screen_time"]["weekday_quota_min"] == quota
    assert count(db, "policy_audit_records") == records  # reading audits nothing


# ----------------------------------------------------------------------------- key rotation
def rotated_app(settings: Settings, fake_clock: FakeClock, fast_hasher: Any, key_id: str) -> Any:
    """The same database served with a new signing key under a new key id."""
    from ogk.bootstrap import build_container  # noqa: PLC0415
    from ogk.main import create_app  # noqa: PLC0415

    pem = generate_dev_keys()["OGK_POLICY_SIGNING_KEY"]
    rotated = settings.model_copy(
        update={"policy_signing_key": SecretStr(pem), "policy_signing_key_id": key_id}
    )
    return create_app(
        rotated, build_container(rotated, clock=fake_clock, hasher=fast_hasher), start_jobs=False
    )


def test_a_signing_key_rotation_raises_the_revision_so_the_etag_changes_with_the_bytes(
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    *,
    settings: Settings,
    fake_clock: FakeClock,
    fast_hasher: Any,
) -> None:
    devices = [enrolled(bclient, home), enrolled(bclient, neighbour)]
    before = {d.device_id: fetch(bclient, d) for d in devices}
    assert {r.headers["ETag"] for r in before.values()} == {'"rev-1"'}

    app = rotated_app(settings, fake_clock, fast_hasher, "k2")
    with TestClient(app, base_url="https://testserver") as client:
        new_key = app.state.container.business.signer.public_key_raw()
        for device in devices:
            old = before[device.device_id]
            response = fetch(client, device, **{"If-None-Match": old.headers["ETag"]})
            document = opened(response, new_key, "k2")
            assert response.headers["ETag"] == '"rev-2"'
            assert response.json()["document"] != old.json()["document"]
            assert document["effective_revision"] == 2
            # Once signed with the new key, the revision stays: same bytes, then 304.
            assert fetch(client, device).json() == response.json()
            assert fetch(client, device, **{"If-None-Match": '"rev-2"'}).status_code == 304
