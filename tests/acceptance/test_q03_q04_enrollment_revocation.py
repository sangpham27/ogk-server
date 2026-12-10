"""Quickstart Q3 (enrollment) and Q4 (revocation) as user journeys (tasks T078, T292).

Scenarios use the spec's current numbering, US2.1 - US2.27 (T078 named the old one). Endpoint
details live in the contract and security tests; these tests follow what a parent and an agent do.

Served routes only: the agent's access token is checked through the devices service, because no
agent route that accepts it is served yet (heartbeats arrive with User Story 3). The WebSocket
close with 4403 on revocation (US2.18) is User Story 3 (T122); the revocation port that will
close it is tested in tests/integration/devices/test_revocation_ports.py.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.shared.domain.errors import PermissionDenied, Unauthenticated
from tests._support.accounts import PASSWORD, create_child, sign_in
from tests.api.devices.conftest import (
    FINGERPRINT,
    EnrolledDevice,
    Household,
    code_rows,
    device_rows,
    enroll,
    enroll_new,
    get_device,
    list_devices,
    new_code,
    refresh,
    remove,
    rename,
    request_code,
    revoke,
    rotated,
)

pytestmark = pytest.mark.req(
    "FR-014",
    "FR-016",
    "FR-016a",
    "FR-017",
    "FR-018",
    "FR-019",
    "FR-020",
    "FR-021",
    "FR-021a",
    "FR-022",
    "FR-022a",
)


def enrolled(response: Any) -> EnrolledDevice:
    assert response.status_code == 201, response.text
    body = response.json()
    return EnrolledDevice(body["device_id"], body["access_token"], body["refresh_token"])


def authenticate(app: Any, token: str) -> Any:
    return app.state.container.business.devices.authenticate.execute(token)


def without_request_id(response: Any) -> dict[str, Any]:
    error: dict[str, Any] = dict(response.json()["error"])
    error.pop("request_id")
    return error


def error_code(response: Any) -> str:
    code: str = response.json()["error"]["code"]
    return code


def no_address_client(app: Any) -> TestClient:
    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await app(scope, receive, send)

    return TestClient(no_peer, base_url="https://testserver", raise_server_exceptions=False)


# ----------------------------------------------------------------------------- Q3: enrollment
def test_q3_consent_pairing_code_and_enrollment(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    *,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    session, child = home.session, home.child_id

    # US2.1: without acknowledging the consent text, no code is issued.
    refused = request_code(bclient, session, child, {"consent_acknowledged": False})
    assert refused.status_code == 422
    # US2.26: acknowledging another consent text version is refused the same way.
    stale = {"consent_acknowledged": True, "consent_text_version": "v0"}
    assert error_code(request_code(bclient, session, child, stale)) == "VALIDATION_FAILED"
    assert code_rows(db) == []

    # US2.3: another household's child looks exactly like a missing one.
    theirs = request_code(bclient, session, neighbour.child_id)
    missing = request_code(bclient, session, str(uuid.uuid4()))
    assert (theirs.status_code, without_request_id(theirs)) == (404, without_request_id(missing))

    # US2.2: an 8-character code shown as XXXX-XXXX, valid 10 minutes, stored only as a hash.
    issued = request_code(bclient, session, child)
    assert issued.status_code == 201, issued.text
    code = issued.json()["code"]
    assert len(code) == 9
    assert code[4] == "-"
    (row,) = code_rows(db)
    assert code.encode() not in bytes(row["code_hash"])
    assert code.replace("-", "") not in str(dict(row))

    # US2.4: the earlier code stays valid; at most 3 unused codes per parent.
    second, third = new_code(bclient, home), new_code(bclient, home)
    fourth = request_code(bclient, session, child)
    assert (fourth.status_code, error_code(fourth)) == (409, "ENROLLMENT_CODE_LIMIT_REACHED")

    # US2.7 and US2.5: the agent types the code in lower case without the dash and is enrolled.
    response = enroll(bclient, code.replace("-", "").lower())
    device = enrolled(response)
    body = response.json()
    assert body["child_id"] == child
    assert body["heartbeat_interval_sec"] == 60
    assert body["policy_signing_public_key"]
    assert str(authenticate(business_app, device.access_token).device_id) == device.device_id
    listed = get_device(bclient, home, device.device_id).json()
    assert (listed["status"], listed["consent"]["text_version"]) == ("ACTIVE", "v1")
    assert listed["consent"]["given_at"]  # copied from the code request
    assert listed["enrolled_at"]  # recorded separately

    # US2.6: a used, an unknown and an expired code all get the same 400.
    used = enroll(bclient, code, fingerprint="fp-another-computer-0001")
    unknown = enroll(bclient, "ZZZZ-ZZZZ", fingerprint="fp-another-computer-0001")
    fake_clock.advance(minutes=10, seconds=1)
    expired = enroll(bclient, second, fingerprint="fp-another-computer-0001")
    for refusal in (used, unknown, expired):
        assert refusal.status_code == 400
        assert without_request_id(refusal) == without_request_id(used)
        assert error_code(refusal) == "PAIRING_CODE_INVALID"

    # US2.9: the same computer cannot be enrolled twice; the refused code stays usable.
    fresh = new_code(bclient, home)
    again = enroll(bclient, fresh)
    assert (again.status_code, error_code(again)) == (409, "DEVICE_ALREADY_ENROLLED")
    assert enrolled(enroll(bclient, fresh, fingerprint="fp-second-computer-00001"))
    assert third  # never used: it simply expires
    assert len(device_rows(db)) == 2


def test_q3_enrollment_attempts_are_rate_limited_per_address(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    # US2.8: more than 10 attempts in 10 minutes from one address are refused with Retry-After.
    for _ in range(10):
        assert enroll(bclient, "ZZZZ-ZZZZ").status_code == 400
    code = new_code(bclient, home)
    limited = enroll(bclient, code)
    assert (limited.status_code, error_code(limited)) == (429, "RATE_LIMITED")
    assert int(limited.headers["Retry-After"]) > 0
    fake_clock.advance(minutes=10)
    assert enroll(bclient, code).status_code == 400  # the window passed, but so did the code
    assert enroll(bclient, new_code(bclient, home)).status_code == 201


# ------------------------------------------------------------------ the agent's credentials
def test_agent_credentials_expire_rotate_and_survive_a_lost_response(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enroll_new(bclient, home)

    # US2.10: after 15 minutes the access token is refused; the agent refreshes.
    fake_clock.advance(minutes=15, seconds=1)
    with pytest.raises(Unauthenticated):
        authenticate(business_app, device.access_token)
    current = rotated(device, refresh(bclient, device, key=str(uuid.uuid4())))
    assert str(authenticate(business_app, current.access_token).device_id) == device.device_id

    # US2.13: the response to the next refresh is lost; the retry with the same key works.
    fake_clock.advance(minutes=20)
    key = str(uuid.uuid4())
    lost = rotated(current, refresh(bclient, current, key=key))
    retried = rotated(current, refresh(bclient, current, key=key))
    assert retried.refresh_token != lost.refresh_token
    with pytest.raises(PermissionDenied):
        authenticate(business_app, lost.access_token)  # the unused successor was revoked

    # US2.11: a wrong fingerprint is refused, and the current credentials stay valid.
    wrong = refresh(bclient, retried, fingerprint="fp-someone-else-computer")
    assert (wrong.status_code, error_code(wrong)) == (401, "REFRESH_INVALID")
    current = rotated(retried, refresh(bclient, retried))

    # US2.24: each refresh gives 90 more days, with no overall limit; then it expires.
    for _ in range(2):
        fake_clock.advance(days=89)
        current = rotated(current, refresh(bclient, current))
    fake_clock.advance(days=90, seconds=1)
    late = refresh(bclient, current)
    assert (late.status_code, error_code(late)) == (401, "REFRESH_INVALID")


def test_a_reused_refresh_token_revokes_the_device(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device = enroll_new(bclient, home)
    current = rotated(device, refresh(bclient, device))

    # US2.12: the old refresh token is presented again: every credential is revoked.
    reused = refresh(bclient, device)
    assert (reused.status_code, error_code(reused)) == (401, "REFRESH_REUSED")
    assert get_device(bclient, home, device.device_id).json()["status"] == "REVOKED"
    refused = refresh(bclient, current)
    assert (refused.status_code, error_code(refused)) == (403, "DEVICE_REVOKED")
    with pytest.raises(PermissionDenied):
        authenticate(business_app, current.access_token)
    # US2.21 (amended 2026-12-07, constitution 1.1.0, R-39): the revocation is audited with the
    # device as actor, the request's address and origin refresh-reuse; it was SYSTEM before.
    db.row_factory = sqlite3.Row
    (entry,) = db.execute(
        "SELECT actor_type, actor_device_id, source_ip_enc, origin FROM household_audit_records"
        " WHERE action = 'DEVICE_REVOKED' AND target_id = ?",
        (device.device_id,),
    ).fetchall()
    assert (entry["actor_type"], entry["actor_device_id"]) == ("DEVICE", device.device_id)
    assert (entry["source_ip_enc"] is not None, entry["origin"]) == (True, "refresh-reuse")


def test_refreshes_are_rate_limited_per_device(bclient: TestClient, home: Household) -> None:
    # US2.14: more than 30 refreshes in 10 minutes from one device.
    current = enroll_new(bclient, home)
    for _ in range(30):
        current = rotated(current, refresh(bclient, current))
    limited = refresh(bclient, current)
    assert (limited.status_code, error_code(limited)) == (429, "RATE_LIMITED")
    assert int(limited.headers["Retry-After"]) > 0


# ---------------------------------------------------------- Q4: the parent manages devices
def test_q4_list_rename_revoke_remove_and_enroll_again(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    *,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    laptop = enroll_new(bclient, home)
    fake_clock.advance(minutes=1)  # listed oldest enrollment first
    desktop = enroll_new(bclient, home, fingerprint="fp-family-desktop-00001")
    sibling = create_child(bclient, home.session, display_name="Sibling").json()["id"]
    enrolled(
        enroll(
            bclient,
            request_code(bclient, home.session, sibling).json()["code"],
            fingerprint="fp-sibling-laptop-000001",
        )
    )
    theirs = enroll_new(bclient, neighbour, fingerprint="fp-neighbour-computer-1")

    # US2.15: the child's devices only, with status, versions, enrollment time and consent.
    devices = list_devices(bclient, home).json()
    assert [d["id"] for d in devices] == [laptop.device_id, desktop.device_id]
    for d in devices:
        assert d["status"] == "ACTIVE"
        assert {"name", "agent_version", "os_version", "enrolled_at", "consent"} <= d.keys()

    # US2.16: another household's device looks exactly like a missing one.
    missing = str(uuid.uuid4())
    for action in (
        lambda d: get_device(bclient, home, d),
        lambda d: rename(bclient, home, d, "Mine now", 1),
        lambda d: revoke(bclient, home, d),
        lambda d: remove(bclient, home, d),
    ):
        foreign, absent = action(theirs.device_id), action(missing)
        assert (foreign.status_code, without_request_id(foreign)) == (
            404,
            without_request_id(absent),
        )
    assert get_device(bclient, neighbour, theirs.device_id).json()["status"] == "ACTIVE"

    # US2.17: a rename based on an outdated version is a conflict; the name is unchanged.
    assert rename(bclient, home, laptop.device_id, "Homework laptop", 1).status_code == 200
    stale = rename(bclient, home, laptop.device_id, "Gaming laptop", 1)
    assert (stale.status_code, error_code(stale)) == (409, "VERSION_CONFLICT")
    assert stale.json()["error"]["details"] == [{"context": {"current_version": 2}}]
    assert get_device(bclient, home, laptop.device_id).json()["name"] == "Homework laptop"

    # US2.18: revoking is immediate, even for an unexpired access token, and final.
    assert revoke(bclient, home, laptop.device_id).json()["status"] == "REVOKED"
    with pytest.raises(PermissionDenied):
        authenticate(business_app, laptop.access_token)
    refused = refresh(bclient, laptop)
    assert (refused.status_code, error_code(refused)) == (403, "DEVICE_REVOKED")
    assert revoke(bclient, home, laptop.device_id).status_code == 409

    # US2.19: removing withdraws consent and hides the device from the default list.
    assert remove(bclient, home, laptop.device_id).status_code == 204
    assert remove(bclient, home, desktop.device_id).status_code == 204  # from ACTIVE
    assert list_devices(bclient, home).json() == []
    removed = list_devices(bclient, home, status="REMOVED").json()
    assert {d["id"] for d in removed} == {laptop.device_id, desktop.device_id}
    assert remove(bclient, home, laptop.device_id).status_code == 404
    db.row_factory = sqlite3.Row
    removals = db.execute(
        "SELECT new_value FROM household_audit_records WHERE action = 'DEVICE_REMOVED'"
    ).fetchall()
    assert [json.loads(r["new_value"])["consent"] for r in removals] == ["WITHDRAWN"] * 2

    # US2.20: the same computer enrolls again as a new device; the old one stays REMOVED.
    again = enrolled(enroll(bclient, new_code(bclient, home), fingerprint=FINGERPRINT))
    assert again.device_id != laptop.device_id
    assert get_device(bclient, home, laptop.device_id).status_code == 200
    assert get_device(bclient, home, laptop.device_id).json()["status"] == "REMOVED"
    assert list_devices(bclient, home).json()[0]["id"] == again.device_id


def test_q4_an_offline_device_learns_of_its_revocation(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enroll_new(bclient, home)
    assert revoke(bclient, home, device.device_id).status_code == 200

    # US2.27: days later, its old credentials get 403 for as long as they would have been valid.
    fake_clock.advance(minutes=10)
    with pytest.raises(PermissionDenied):
        authenticate(business_app, device.access_token)
    fake_clock.advance(days=30)
    refused = refresh(bclient, device)
    assert (refused.status_code, error_code(refused)) == (403, "DEVICE_REVOKED")
    fake_clock.advance(days=60)  # past the refresh token's 90 days
    assert refresh(bclient, device).status_code == 401


def test_q4_a_device_that_cannot_refresh_is_removed_and_enrolled_again(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    # US2.25: an ACTIVE device whose refresh token expired.
    stuck = enroll_new(bclient, home)
    fake_clock.advance(days=91)
    assert refresh(bclient, stuck).status_code == 401
    parent = Household(sign_in(business_app, "parent@example.test", PASSWORD), home.child_id)
    assert remove(bclient, parent, stuck.device_id).status_code == 204
    again = enrolled(enroll(bclient, new_code(bclient, parent)))
    assert again.device_id != stuck.device_id


# ------------------------------------------------------------ audit and data protection
def test_device_changes_are_audited_and_secrets_stored_only_as_hashes(
    business_app: Any, bclient: TestClient, home: Household, migrated_db: Path
) -> None:
    code = new_code(bclient, home)
    device = enrolled(enroll(bclient, code))
    current = rotated(device, refresh(bclient, device))
    assert rename(bclient, home, device.device_id, "Renamed PC", 1).status_code == 200
    assert revoke(bclient, home, device.device_id).status_code == 200
    assert remove(bclient, home, device.device_id).status_code == 204

    # US2.21: one entry per change, with its actor; names only as "[changed]".
    with contextlib.closing(sqlite3.connect(migrated_db)) as db:
        rows = db.execute(
            "SELECT action, actor_type, new_value FROM household_audit_records"
            " WHERE target_type IN ('DEVICE', 'ENROLLMENT_CODE') ORDER BY seq"
        ).fetchall()
    assert [(a, t) for a, t, _ in rows] == [
        ("ENROLLMENT_CODE_ISSUED", "PARENT"),
        ("DEVICE_ENROLLED", "DEVICE"),
        ("DEVICE_RENAMED", "PARENT"),
        ("DEVICE_REVOKED", "PARENT"),
        ("DEVICE_REMOVED", "PARENT"),
    ]
    assert all("Renamed PC" not in (v or "") and "Study PC" not in (v or "") for *_, v in rows)

    # US2.22: the raw database holds no pairing code, fingerprint or token.
    business_app.state.container.engine.dispose()
    raw = migrated_db.read_bytes()
    for secret in (code, FINGERPRINT, device.access_token, current.refresh_token):
        assert secret.encode() not in raw


def test_a_change_without_a_client_address_changes_nothing(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    # US2.23: the parent's code request and the agent's enrollment both need an address.
    no_address = no_address_client(business_app)
    refused = request_code(no_address, home.session, home.child_id)
    assert (refused.status_code, error_code(refused)) == (503, "CLIENT_ADDRESS_UNAVAILABLE")
    assert code_rows(db) == []
    code = new_code(bclient, home)
    refused = enroll(no_address, code)
    assert (refused.status_code, error_code(refused)) == (503, "CLIENT_ADDRESS_UNAVAILABLE")
    assert device_rows(db) == []
    assert enroll(bclient, code).status_code == 201  # the code stayed unused
