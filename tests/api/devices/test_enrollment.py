"""Enrollment contract tests (tasks T079): pairing-code format, the limit, consent required.

The enrollment call itself (``/device/enrollments``) is added with the enrollment group; this file
starts with the code request. Responses are validated against contracts/openapi.yaml.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.config import Settings
from tests.api.devices.conftest import CONSENT, Household, code_rows, request_code
from tests.conftest import START

pytestmark = [pytest.mark.api, pytest.mark.req("FR-016", "FR-016a", "FR-017")]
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


def test_only_a_keyed_hash_of_the_code_is_stored(
    bclient: TestClient,
    business_app: Any,
    home: Household,
    db: sqlite3.Connection,
    migrated_db: Path,
) -> None:
    settings: Settings = business_app.state.container.settings
    code = request_code(bclient, home.session, home.child_id).json()["code"]
    business_app.state.container.engine.dispose()  # flush the WAL into the database file
    (row,) = code_rows(db)
    canonical = code.replace("-", "")
    expected = hmac.new(settings.index_key_bytes(), canonical.encode(), hashlib.sha256).digest()
    assert row["code_hash"] == expected
    stored = b"".join(p.read_bytes() for p in migrated_db.parent.glob(migrated_db.name + "*"))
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
