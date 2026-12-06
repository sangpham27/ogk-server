"""Pairing codes and consent (tasks T284; FR-016a, FR-019, FR-022a; US2.2 - US2.5, US2.26).

A code is issued only when the parent acknowledges the consent text version set in the server
configuration; the consent time is the request time. A parent holds at most 3 unused, unexpired
codes across all their children. Another household's child is answered like a missing one.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.devices.infrastructure.repositories import SqlEnrollmentCodeRepository
from ogk.platform.clock import FakeClock
from tests.api.devices.conftest import (
    CONSENT,
    Household,
    code_rows,
    device_rows,
    enroll,
    request_code,
)
from tests.conftest import START

pytestmark = [pytest.mark.api, pytest.mark.req("FR-016a", "FR-019", "FR-022a")]
STORED_START = START.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def without_request_id(response: Any) -> dict[str, Any]:
    body: dict[str, Any] = response.json()
    body["error"].pop("request_id")
    return body


def test_another_households_child_looks_like_a_missing_one(
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    theirs = request_code(bclient, home.session, neighbour.child_id)
    missing = request_code(bclient, home.session, str(uuid.uuid4()))
    contract.assert_error(theirs, 404, "NOT_FOUND")
    contract.assert_error(missing, 404, "NOT_FOUND")
    assert without_request_id(theirs) == without_request_id(missing)
    assert code_rows(db) == []


def test_the_limit_counts_codes_across_all_children(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    second = bclient.post(
        "/api/v1/children",
        json={"display_name": "Sib", "age_band": "AGE_12_14", "time_zone": "Europe/Berlin"},
        headers=home.session.headers(),
    )
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]
    assert request_code(bclient, home.session, home.child_id).status_code == 201
    assert request_code(bclient, home.session, home.child_id).status_code == 201
    assert request_code(bclient, home.session, second_id).status_code == 201
    for child in (home.child_id, second_id):
        contract.assert_error(
            request_code(bclient, home.session, child), 409, "ENROLLMENT_CODE_LIMIT_REACHED"
        )
    assert len(code_rows(db)) == 3


def test_the_limit_is_per_parent(
    bclient: TestClient, home: Household, neighbour: Household
) -> None:
    for _ in range(3):
        assert request_code(bclient, home.session, home.child_id).status_code == 201
    assert request_code(bclient, neighbour.session, neighbour.child_id).status_code == 201


def test_an_earlier_code_stays_valid_when_a_new_one_is_requested(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    request_code(bclient, home.session, home.child_id)
    request_code(bclient, home.session, home.child_id)
    rows = code_rows(db)
    assert len(rows) == 2
    assert all(r["consumed_at"] is None and r["revoked_at"] is None for r in rows)


def test_expired_codes_do_not_count(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    for _ in range(3):
        request_code(bclient, home.session, home.child_id)
    fake_clock.advance(minutes=9, seconds=59)
    assert request_code(bclient, home.session, home.child_id).status_code == 409
    fake_clock.advance(seconds=1)  # the first three expire now
    assert request_code(bclient, home.session, home.child_id).status_code == 201


@pytest.mark.parametrize("column", ["consumed_at", "revoked_at"], ids=["used", "revoked"])
def test_used_or_revoked_codes_do_not_count(
    bclient: TestClient, home: Household, db: sqlite3.Connection, column: str
) -> None:
    for _ in range(3):
        request_code(bclient, home.session, home.child_id)
    first = code_rows(db)[0]["id"]
    db.execute(f"UPDATE enrollment_codes SET {column} = ? WHERE id = ?", (STORED_START, first))  # noqa: S608
    assert request_code(bclient, home.session, home.child_id).status_code == 201


@pytest.mark.parametrize("version", ["v2", "v1.1", "v0"])
def test_a_consent_version_other_than_the_configured_one_is_refused(
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    contract: Any,
    version: str,
) -> None:
    refused = request_code(
        bclient,
        home.session,
        home.child_id,
        {"consent_acknowledged": True, "consent_text_version": version},
    )
    error = contract.assert_error(refused, 422, "VALIDATION_FAILED")
    assert {d.get("field") for d in error["details"]} == {"consent_text_version"}
    assert code_rows(db) == []


def test_consent_is_recorded_at_the_request_time(
    bclient: TestClient, home: Household, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    fake_clock.advance(minutes=3)
    request_code(bclient, home.session, home.child_id)
    (row,) = code_rows(db)
    at = fake_clock.now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    assert row["consent_at"] == row["created_at"] == at
    assert row["consent_text_version"] == CONSENT["consent_text_version"]
    assert row["parent_id"] == str(home.session.user_id)
    assert row["child_id"] == home.child_id
    assert row["consumed_at"] is None
    assert row["consumed_device_id"] is None
    assert row["revoked_at"] is None


def test_issuing_a_code_is_audited_without_the_code(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    code = request_code(bclient, home.session, home.child_id).json()["code"]
    (row,) = code_rows(db)
    entries = db.execute(
        "SELECT action, target_type, target_id, actor_type, actor_user_id, actor_device_id,"
        " source_ip_enc IS NOT NULL, previous_value, new_value FROM household_audit_records"
        " WHERE parent_id = ? AND action = 'ENROLLMENT_CODE_ISSUED'",
        (str(home.session.user_id),),
    ).fetchall()
    assert len(entries) == 1
    action, target_type, target_id, actor, user, device, has_ip, before, after = entries[0]
    assert (action, target_type, target_id) == (
        "ENROLLMENT_CODE_ISSUED",
        "ENROLLMENT_CODE",
        row["id"],
    )
    assert (actor, user, device, has_ip) == ("PARENT", str(home.session.user_id), None, 1)
    assert before is None
    assert json.loads(after) == {
        "child_id": home.child_id,
        "consent_text_version": "v1",
        "expires_at": row["expires_at"],
    }
    for form in (code, code.replace("-", "")):
        assert form not in after


def test_a_refused_request_is_not_audited(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    for _ in range(4):
        request_code(bclient, home.session, home.child_id)
    request_code(
        bclient,
        home.session,
        home.child_id,
        {"consent_acknowledged": True, "consent_text_version": "v9"},
    )
    issued = db.execute(
        "SELECT count(*) FROM household_audit_records WHERE action = 'ENROLLMENT_CODE_ISSUED'"
    ).fetchone()[0]
    assert issued == 3


def test_the_limit_holds_for_simultaneous_requests(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Count and insert share one ``BEGIN IMMEDIATE`` transaction, so the limit cannot be raced.

    A pause right after the count widens the window: without the write lock taken up front, both
    requests would count 2 codes and both would issue a third.
    """
    for _ in range(2):
        assert request_code(bclient, home.session, home.child_id).status_code == 201
    counted = SqlEnrollmentCodeRepository.count_usable

    def slow_count(self: SqlEnrollmentCodeRepository, parent_id: uuid.UUID, now: Any) -> int:
        result = counted(self, parent_id, now)
        time.sleep(0.3)
        return result

    monkeypatch.setattr(SqlEnrollmentCodeRepository, "count_usable", slow_count)
    start = threading.Barrier(2)

    def attempt(_: int) -> int:
        client = TestClient(business_app, base_url="https://testserver")
        start.wait()
        return int(request_code(client, home.session, home.child_id).status_code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(attempt, range(2)))
    assert statuses == [201, 409]
    assert len(code_rows(db)) == 3


def test_a_code_request_without_a_client_address_issues_no_code(
    business_app: Any, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    """The issue is audited with its source address, so no address means no code (R-14)."""

    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await business_app(scope, receive, send)

    client = TestClient(no_peer, base_url="https://testserver", raise_server_exceptions=False)
    refused = request_code(client, home.session, home.child_id)
    contract.assert_error(refused, 503, "CLIENT_ADDRESS_UNAVAILABLE")
    assert code_rows(db) == []
    audited = db.execute(
        "SELECT count(*) FROM household_audit_records WHERE action = ?", ("ENROLLMENT_CODE_ISSUED",)
    )
    assert audited.fetchone()[0] == 0


def test_enrollment_copies_the_consent_and_keeps_its_own_time(
    bclient: TestClient, home: Household, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    """US2.5, FR-019: consent was given at the code request, not at enrollment."""
    code = request_code(bclient, home.session, home.child_id).json()["code"]
    (issued,) = code_rows(db)
    fake_clock.advance(minutes=7)
    assert enroll(bclient, code).status_code == 201
    (device,) = device_rows(db)
    assert device["consent_by_user_id"] == str(home.session.user_id)
    assert device["consent_at"] == issued["consent_at"]
    assert device["consent_text_version"] == issued["consent_text_version"] == "v1"
    assert device["enrolled_at"] == fake_clock.now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    assert device["enrolled_at"] != device["consent_at"]
