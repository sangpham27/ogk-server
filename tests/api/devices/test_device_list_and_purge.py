"""The child's device list (tasks T288, list part; FR-014, FR-021; US2.15, US2.19).

Without a filter the list shows ACTIVE and REVOKED devices; REMOVED devices appear only with
``status=REMOVED``. Only the child's own devices are listed, oldest enrollment first.

The purge of REVOKED and REMOVED devices 90 days after the change (FR-021a) needs to know that no
other data refers to a device; that data arrives with later stories, so the purge tests are
written with it (see tasks T288).
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API, create_child
from tests.api.conftest import schema_errors
from tests.api.devices.conftest import (
    Household,
    enroll,
    enroll_new,
    list_devices,
    remove,
    revoke,
)

pytestmark = [pytest.mark.api, pytest.mark.req("FR-021")]


@pytest.fixture
def three(bclient: TestClient, home: Household, fake_clock: FakeClock) -> dict[str, str]:
    """One ACTIVE, one REVOKED and one REMOVED device of the same child, enrolled in that order."""
    ids = {}
    for n, status in enumerate(("ACTIVE", "REVOKED", "REMOVED")):
        ids[status] = enroll_new(bclient, home, fingerprint=f"fp-computer-number-{n:04d}").device_id
        fake_clock.advance(minutes=1)
    assert revoke(bclient, home, ids["REVOKED"]).status_code == 200
    assert remove(bclient, home, ids["REMOVED"]).status_code == 204
    return ids


def listed(response: Any) -> list[tuple[str, str]]:
    assert response.status_code == 200, response.text
    return [(d["id"], d["status"]) for d in response.json()]


def test_by_default_active_and_revoked_devices_are_listed(
    bclient: TestClient, home: Household, three: dict[str, str]
) -> None:
    response = list_devices(bclient, home)
    for device in response.json():
        assert schema_errors(device, "Device") == []
    assert listed(response) == [(three["ACTIVE"], "ACTIVE"), (three["REVOKED"], "REVOKED")]


@pytest.mark.parametrize("status", ["ACTIVE", "REVOKED", "REMOVED"])
def test_a_status_filter_lists_only_that_status(
    bclient: TestClient, home: Household, three: dict[str, str], status: str
) -> None:
    assert listed(list_devices(bclient, home, status=status)) == [(three[status], status)]


@pytest.mark.parametrize("status", ["DELETION_PENDING", "active", "ALL"])
def test_an_unknown_status_filter_is_rejected(
    bclient: TestClient, home: Household, status: str
) -> None:
    assert list_devices(bclient, home, status=status).status_code == 422


def test_only_the_childs_own_devices_are_listed(
    bclient: TestClient, home: Household, neighbour: Household
) -> None:
    mine = enroll_new(bclient, home).device_id
    sibling = create_child(bclient, home.session, display_name="Sibling").json()["id"]
    code = bclient.post(
        f"{API}/children/{sibling}/enrollment-codes",
        json={"consent_acknowledged": True, "consent_text_version": "v1"},
        headers=home.session.headers(),
    ).json()["code"]
    assert enroll(bclient, code, fingerprint="fp-sibling-computer-01").status_code == 201
    enroll_new(bclient, neighbour, fingerprint="fp-neighbour-computer-1")

    assert [d["id"] for d in list_devices(bclient, home).json()] == [mine]


def test_a_child_without_devices_has_an_empty_list(bclient: TestClient, home: Household) -> None:
    assert list_devices(bclient, home).json() == []
