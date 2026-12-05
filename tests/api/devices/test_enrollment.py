"""Enrollment contract tests (tasks T079): pairing-code format, the limit, consent required.

The enrollment call itself (``/device/enrollments``) is added with the enrollment group; this file
starts with the code request. Responses are validated against contracts/openapi.yaml.
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import hashlib
import hmac
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.platform.web.timestamps import api_timestamp as api_ts
from tests.api.devices.conftest import (
    CONSENT,
    FINGERPRINT,
    Household,
    code_rows,
    device_rows,
    enroll,
    new_code,
    request_code,
)
from tests.conftest import START

pytestmark = [pytest.mark.api, pytest.mark.req("FR-016", "FR-016a", "FR-017", "FR-018", "FR-019")]
SHOWN = re.compile(r"^[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}$")


def test_a_code_is_shown_once_as_two_groups_of_four(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    body = contract.assert_matches(
        request_code(bclient, home.session, home.child_id), "EnrollmentCode", status=201
    )
    assert SHOWN.match(body["code"])
    assert body["child_id"] == home.child_id
    expires = START + dt.timedelta(minutes=10)
    assert body["expires_at"] == expires.strftime("%Y-%m-%dT%H:%M:%S.000Z")  # request + 10 min
    assert set(body) == {"code", "expires_at", "child_id"}


def database_bytes(path: Path, scratch: Path) -> bytes:
    """Every page of the database, read from a copy made with SQLite's backup API.

    The live files are held open by the application (WAL and shared memory), and Windows may
    refuse to read them. The backup copies every page through SQLite, committed WAL content and
    free pages included, and the copy is read after its only connection is closed.
    """
    scratch.mkdir()
    copy = scratch / "copy.sqlite3"
    with (
        contextlib.closing(sqlite3.connect(path)) as source,
        contextlib.closing(sqlite3.connect(copy)) as target,
    ):
        source.backup(target)
    return b"".join(p.read_bytes() for p in sorted(scratch.iterdir()))


def test_only_a_keyed_hash_of_the_code_is_stored(
    bclient: TestClient,
    business_app: Any,
    *,
    home: Household,
    db: sqlite3.Connection,
    migrated_db: Path,
    tmp_path: Path,
) -> None:
    settings: Settings = business_app.state.container.settings
    code = request_code(bclient, home.session, home.child_id).json()["code"]
    business_app.state.container.engine.dispose()  # flush the WAL into the database file
    (row,) = code_rows(db)
    canonical = code.replace("-", "")
    expected = hmac.new(settings.index_key_bytes(), canonical.encode(), hashlib.sha256).digest()
    assert row["code_hash"] == expected
    stored = database_bytes(migrated_db, tmp_path / "scan")
    assert expected in stored  # the scan sees the stored rows
    for form in (code, canonical, canonical.lower()):
        assert form.encode() not in stored


@pytest.mark.parametrize(
    "body",
    [
        {"consent_text_version": "v1"},
        {"consent_acknowledged": False, "consent_text_version": "v1"},
        {"consent_acknowledged": "true", "consent_text_version": "v1"},
        {"consent_acknowledged": True},
        {"consent_acknowledged": True, "consent_text_version": "1"},
        {**CONSENT, "child_name": "Kid"},
        {},
    ],
    ids=[
        "no-acknowledgement",
        "declined",
        "string-true",
        "no-version",
        "malformed-version",
        "extra-field",
        "empty",
    ],
)
def test_no_code_without_consent(
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    contract: Any,
    body: dict[str, Any],
) -> None:
    contract.assert_error(
        request_code(bclient, home.session, home.child_id, body), 422, "VALIDATION_FAILED"
    )
    assert code_rows(db) == []


def test_a_parent_holds_at_most_three_unused_codes(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    codes = [request_code(bclient, home.session, home.child_id) for _ in range(3)]
    assert [r.status_code for r in codes] == [201, 201, 201]
    assert len({r.json()["code"] for r in codes}) == 3
    refused = request_code(bclient, home.session, home.child_id)
    contract.assert_error(refused, 409, "ENROLLMENT_CODE_LIMIT_REACHED")
    assert all(r.json()["code"] not in refused.text for r in codes)
    assert len(code_rows(db)) == 3


def test_a_code_request_needs_the_csrf_token(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    refused = request_code(bclient, home.session, home.child_id, csrf=False)
    contract.assert_error(refused, 403, "CSRF_FAILED")
    assert code_rows(db) == []


def test_a_code_request_needs_a_parent_session(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    refused = bclient.post(f"/api/v1/children/{home.child_id}/enrollment-codes", json=CONSENT)
    assert refused.status_code == 401
    assert code_rows(db) == []


# --------------------------------------------------------------------- enrollment (US2.5 - US2.9)
def test_enrollment_returns_credentials_and_the_signing_key(
    business_app: Any, bclient: TestClient, home: Household, contract: Any, fake_clock: FakeClock
) -> None:
    code = new_code(bclient, home)
    fake_clock.advance(minutes=2)
    body = contract.assert_matches(enroll(bclient, code), "EnrollmentResult", status=201)
    signer = business_app.state.container.business.signer
    assert body["child_id"] == home.child_id
    assert body["policy_signing_public_key"] == base64.b64encode(signer.public_key_raw()).decode()
    assert body["signing_key_id"] == business_app.state.container.settings.policy_signing_key_id
    assert body["heartbeat_interval_sec"] == 60
    now = fake_clock.now()
    assert body["server_time"] == api_ts(now)
    assert body["access_expires_at"] == api_ts(now + dt.timedelta(minutes=15))
    assert body["refresh_expires_at"] == api_ts(now + dt.timedelta(days=90))
    assert body["access_token"] != body["refresh_token"]


def test_the_device_is_registered_with_hashes_only(
    business_app: Any,
    bclient: TestClient,
    *,
    home: Household,
    db: sqlite3.Connection,
    migrated_db: Path,
    tmp_path: Path,
) -> None:
    code = new_code(bclient, home)
    body = enroll(bclient, code).json()
    business_app.state.container.engine.dispose()
    (device,) = device_rows(db)
    settings: Settings = business_app.state.container.settings
    key = settings.index_key_bytes()
    assert device["id"] == body["device_id"]
    assert device["status"] == "ACTIVE"
    assert device["name"] == "Study PC"
    assert (
        device["fingerprint_hmac"] == hmac.new(key, FINGERPRINT.encode(), hashlib.sha256).digest()
    )
    kinds = db.execute(
        "SELECT kind, token_hash FROM device_credentials WHERE device_id = ? ORDER BY kind",
        (device["id"],),
    ).fetchall()
    assert [k for k, _ in kinds] == ["ACCESS", "REFRESH"]
    assert {h for _, h in kinds} == {
        hashlib.sha256(body["access_token"].encode()).digest(),
        hashlib.sha256(body["refresh_token"].encode()).digest(),
    }
    families = db.execute(
        "SELECT count(DISTINCT family_id) FROM device_credentials WHERE device_id = ?",
        (device["id"],),
    ).fetchone()[0]
    assert families == 1
    status = db.execute("SELECT * FROM device_status WHERE device_id = ?", (device["id"],))
    assert status.fetchone() is not None  # the 1:1 status row exists from the start
    (used,) = code_rows(db)
    assert used["consumed_device_id"] == device["id"]
    assert used["consumed_at"] == device["enrolled_at"]
    stored = database_bytes(migrated_db, tmp_path / "scan")
    assert hashlib.sha256(body["refresh_token"].encode()).digest() in stored  # the scan sees rows
    for secret in (body["access_token"], body["refresh_token"], FINGERPRINT, code):
        assert secret.encode() not in stored


def test_enrollment_is_recorded_as_a_security_event(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device_id = enroll(bclient, new_code(bclient, home)).json()["device_id"]
    events = db.execute(
        "SELECT type, user_id, device_id, source_ip_enc IS NOT NULL FROM security_events"
        " WHERE type LIKE 'ENROLLMENT_%'"
    ).fetchall()
    assert events == [("ENROLLMENT_SUCCEEDED", str(home.session.user_id), device_id, 1)]


@pytest.mark.parametrize(
    "typed",
    [str.lower, lambda c: c.replace("-", ""), lambda c: c.replace("-", "").lower()],
    ids=["lower", "no-dash", "lower-no-dash"],
)
def test_case_and_the_dash_do_not_matter_when_enrolling(
    bclient: TestClient, home: Household, typed: Any
) -> None:
    assert enroll(bclient, typed(new_code(bclient, home))).status_code == 201


def test_unknown_expired_and_used_codes_look_the_same(
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    contract: Any,
    fake_clock: FakeClock,
) -> None:
    used = new_code(bclient, home)
    assert enroll(bclient, used, fingerprint="fp-first-computer-0001").status_code == 201
    expired = new_code(bclient, home)
    fake_clock.advance(minutes=10)
    responses = {
        "unknown": enroll(bclient, "ZZZZ-ZZZZ"),
        "malformed": enroll(bclient, "ZZZZ-ZZZI"),
        "expired": enroll(bclient, expired),
        "used": enroll(bclient, used),
    }
    bodies = []
    for response in responses.values():
        contract.assert_error(response, 400, "PAIRING_CODE_INVALID")
        body = response.json()
        body["error"].pop("request_id")
        bodies.append(body)
    assert all(b == bodies[0] for b in bodies)
    assert len(device_rows(db)) == 1
    failures = db.execute(
        "SELECT count(*) FROM security_events WHERE type = 'ENROLLMENT_FAILED'"
    ).fetchone()[0]
    assert failures == 4


@pytest.mark.parametrize(
    "change",
    [
        {"device_fingerprint": "short"},
        {"device_name": ""},
        {"device_name": "x" * 65},
        {"agent_version": "x" * 33},
        {"os_version": "x" * 65},
        {"child_id": "00000000-0000-0000-0000-000000000000"},
    ],
    ids=["short-fingerprint", "empty-name", "long-name", "long-agent", "long-os", "extra-field"],
)
def test_a_malformed_enrollment_is_refused_and_the_code_stays_unused(
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    contract: Any,
    change: dict[str, Any],
) -> None:
    code = new_code(bclient, home)
    body = {
        "pairing_code": code,
        "device_fingerprint": FINGERPRINT,
        "device_name": "Study PC",
        "agent_version": "1.0.0",
        "os_version": "Windows 11",
        **change,
    }
    refused = bclient.post("/api/v1/device/enrollments", json=body)
    contract.assert_error(refused, 422, "VALIDATION_FAILED")
    assert device_rows(db) == []
    assert code_rows(db)[0]["consumed_at"] is None


def test_more_than_ten_attempts_from_one_address_are_rate_limited(
    bclient: TestClient, home: Household, contract: Any, fake_clock: FakeClock
) -> None:
    for _ in range(10):
        assert enroll(bclient, "ZZZZ-ZZZZ").status_code == 400
    fake_clock.advance(minutes=5)
    code = new_code(bclient, home)
    limited = enroll(bclient, code)
    contract.assert_error(limited, 429, "RATE_LIMITED")
    assert 0 < int(limited.headers["Retry-After"]) <= 300
    fake_clock.advance(minutes=5)  # the window has passed; the code is 5 minutes old
    assert enroll(bclient, code).status_code == 201  # the refusal did not use the code


def test_an_enrollment_without_a_client_address_is_refused(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    code = new_code(bclient, home)

    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await business_app(scope, receive, send)

    client = TestClient(no_peer, base_url="https://testserver", raise_server_exceptions=False)
    contract.assert_error(enroll(client, code), 503, "CLIENT_ADDRESS_UNAVAILABLE")
    assert device_rows(db) == []
    assert code_rows(db)[0]["consumed_at"] is None
