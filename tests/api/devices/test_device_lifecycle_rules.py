"""Enrollment against existing devices (tasks T285, enrollment part; FR-021; US2.9, US2.20, US2.25).

A computer has at most one ACTIVE device. Enrolling it again while that device is ACTIVE is 409
DEVICE_ALREADY_ENROLLED, telling the parent to remove the old device first, and the code stays
unused. Once the old device is REVOKED or REMOVED, the same computer enrolls as a *new* device and
the old row is left unchanged: a device is never reactivated.

The revoke and remove routes arrive with the device-management tasks (T093, T094); until then the
old device's status is set directly in the database. The revoke and remove guards themselves are
covered in the domain (T081).
"""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.api.devices.conftest import Household, code_rows, device_rows, enroll, new_code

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
