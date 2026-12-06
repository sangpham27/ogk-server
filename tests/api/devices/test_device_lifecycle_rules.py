"""Enrollment against existing devices (tasks T285, enrollment part; FR-021; US2.9, US2.20, US2.25).

A computer has at most one ACTIVE device. Enrolling it again while that device is ACTIVE is 409
DEVICE_ALREADY_ENROLLED, telling the parent to remove the old device first, and the code stays
unused. Once the old device is REVOKED or REMOVED, the same computer enrolls as a *new* device and
the old row is left unchanged: a device is never reactivated.

The parent's revoke and remove routes (T093, T094) follow the lifecycle: only an ACTIVE device can
be revoked (else 409, nothing changes); ACTIVE and REVOKED devices can be removed; removing a
REMOVED device is 404. The first re-enrollment tests set the old status directly; the last ones
go through the routes.
"""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.api.devices.conftest import (
    Household,
    code_rows,
    device_rows,
    enroll,
    new_code,
    remove,
    revoke,
)

pytestmark = [pytest.mark.api, pytest.mark.req("FR-021")]
LATER = "2026-11-29T09:00:00.000000Z"


def test_an_active_computer_cannot_enroll_again(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    assert enroll(bclient, new_code(bclient, home)).status_code == 201
    second = new_code(bclient, home)
    error = contract.assert_error(enroll(bclient, second), 409, "DEVICE_ALREADY_ENROLLED")
    assert "remove" in error["message"].lower()
    assert len(device_rows(db)) == 1
    unused = [r for r in code_rows(db) if r["consumed_at"] is None]
    assert len(unused) == 1  # the second code stays unused


def test_an_active_computer_is_refused_even_for_another_household(
    bclient: TestClient, home: Household, neighbour: Household, contract: Any
) -> None:
    assert enroll(bclient, new_code(bclient, home)).status_code == 201
    refused = enroll(bclient, new_code(bclient, neighbour))
    contract.assert_error(refused, 409, "DEVICE_ALREADY_ENROLLED")


def test_an_invalid_code_is_reported_before_the_fingerprint(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    """Without a valid code, nothing is revealed about which computers are enrolled."""
    assert enroll(bclient, new_code(bclient, home)).status_code == 201
    contract.assert_error(enroll(bclient, "ZZZZ-ZZZZ"), 400, "PAIRING_CODE_INVALID")


@pytest.mark.parametrize(
    ("status", "column"), [("REVOKED", "revoked_at"), ("REMOVED", "removed_at")]
)
def test_a_revoked_or_removed_computer_enrolls_as_a_new_device(
    bclient: TestClient, home: Household, db: sqlite3.Connection, status: str, column: str
) -> None:
    first = enroll(bclient, new_code(bclient, home)).json()["device_id"]
    db.execute(
        f"UPDATE devices SET status = ?, {column} = ?, version = version + 1 WHERE id = ?",  # noqa: S608
        (status, LATER, first),
    )
    before = dict(device_rows(db)[0])
    again = enroll(bclient, new_code(bclient, home))
    assert again.status_code == 201, again.text
    assert again.json()["device_id"] != first
    rows = {r["id"]: dict(r) for r in device_rows(db)}
    assert rows[first] == before  # the old device is left exactly as it was
    assert rows[again.json()["device_id"]]["status"] == "ACTIVE"


def enrolled_id(client: TestClient, home: Household) -> str:
    response = enroll(client, new_code(client, home))
    assert response.status_code == 201, response.text
    return str(response.json()["device_id"])


@pytest.mark.parametrize("status", ["REVOKED", "REMOVED"])
def test_only_an_active_device_can_be_revoked(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any, status: str
) -> None:
    device_id = enrolled_id(bclient, home)
    first = revoke if status == "REVOKED" else remove
    assert first(bclient, home, device_id).status_code in (200, 204)
    before = dict(device_rows(db)[0])

    contract.assert_error(revoke(bclient, home, device_id), 409, "CONFLICT")
    assert dict(device_rows(db)[0]) == before  # nothing changed, revocation is final


@pytest.mark.parametrize("revoked_first", [False, True], ids=["from_active", "from_revoked"])
def test_active_and_revoked_devices_can_be_removed(
    bclient: TestClient, home: Household, db: sqlite3.Connection, revoked_first: bool
) -> None:
    device_id = enrolled_id(bclient, home)
    if revoked_first:
        assert revoke(bclient, home, device_id).status_code == 200
    assert remove(bclient, home, device_id).status_code == 204
    (row,) = device_rows(db)
    assert row["status"] == "REMOVED"
    assert row["removed_at"] is not None
    assert (row["revoked_at"] is not None) is revoked_first


def test_removing_a_removed_device_is_404(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    device_id = enrolled_id(bclient, home)
    assert remove(bclient, home, device_id).status_code == 204
    before = dict(device_rows(db)[0])
    contract.assert_error(remove(bclient, home, device_id), 404, "NOT_FOUND")
    assert dict(device_rows(db)[0]) == before


@pytest.mark.parametrize("via", ["revoke", "remove"])
def test_after_revoke_or_remove_the_computer_enrolls_again(
    bclient: TestClient, home: Household, db: sqlite3.Connection, via: str
) -> None:
    """US2.20 and US2.25: e.g. an agent that can no longer refresh is removed and re-enrolled."""
    old = enrolled_id(bclient, home)
    action = revoke if via == "revoke" else remove
    assert action(bclient, home, old).status_code in (200, 204)
    before = {r["id"]: dict(r) for r in device_rows(db)}[old]

    new = enrolled_id(bclient, home)

    rows = {r["id"]: dict(r) for r in device_rows(db)}
    assert new != old
    assert rows[old] == before
    assert rows[new]["status"] == "ACTIVE"
