"""The child's device list (tasks T288, list part; FR-014, FR-021; US2.15, US2.19).

Without a filter the list shows ACTIVE and REVOKED devices; REMOVED devices appear only with
``status=REMOVED``. Only the child's own devices are listed, oldest enrollment first.

``purge_removed_devices`` deletes a REVOKED or REMOVED device 90 days after the change
(``coalesce(removed_at, revoked_at)``; FR-021a), once no other data refers to it (data-model.md
§3.3). It never relies on the foreign-key cascade to delete referencing data early, so it waits:

- for the device's credentials, kept on the revocation list until ``expires_at + 24 h``;
- for every ``DeviceReferenceChecker`` (commands, privacy, child requests: T236).

Its daily usage rows, events and sync records are deleted explicitly with it (US5, T361,
research R-68; tests/integration/devices/test_purge_usage_and_events.py).

Household audit entries and security events about the device survive it.
"""

from __future__ import annotations

import dataclasses
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.devices.application.services import DevicesServices
from ogk.platform.clock import FakeClock
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken
from tests._support.accounts import API, PASSWORD, create_child, sign_in
from tests.api.conftest import schema_errors
from tests.api.devices.conftest import (
    Household,
    device_rows,
    enroll,
    enroll_new,
    list_devices,
    remove,
    revoke,
    security_events,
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


# --------------------------------------------------------------------- purge
def run_jobs(services: DevicesServices) -> None:
    """The nightly order: retention first (credentials, codes), then the purge."""
    services.cleanup.run(CancelToken())
    services.purge.run(CancelToken())


@pytest.fixture
def services(business_app: Any) -> DevicesServices:
    devices: DevicesServices = business_app.state.container.business.devices
    return devices


def ids(db: sqlite3.Connection) -> list[str]:
    return [r["id"] for r in device_rows(db)]


def test_a_revoked_device_is_purged_once_its_credentials_are_gone(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    device = enroll_new(bclient, home).device_id
    assert revoke(bclient, home, device).status_code == 200
    events = len(security_events(db, "ENROLLMENT_SUCCEEDED"))

    fake_clock.advance(days=90, seconds=1)  # 90 days, but the refresh token is still listed
    run_jobs(services)
    assert ids(db) == [device]

    fake_clock.advance(days=1)  # the revoked refresh token is gone (expires_at + 24 h)
    run_jobs(services)
    assert ids(db) == []
    assert db.execute("SELECT count(*) FROM device_status").fetchone()[0] == 0
    db.row_factory = sqlite3.Row
    actions = [
        r["action"]
        for r in db.execute(
            "SELECT action FROM household_audit_records WHERE target_id = ? ORDER BY seq",
            (device,),
        )
    ]
    assert actions == ["DEVICE_ENROLLED", "DEVICE_REVOKED"]  # the audit survives the device
    assert len(security_events(db, "ENROLLMENT_SUCCEEDED")) == events
    container = business_app.state.container
    assert container.uow.run(
        lambda uow: container.business.audit.verify_household_chain(uow, home.session.user_id),
        write=False,
    )


def test_the_90_days_count_from_the_last_change(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    device = enroll_new(bclient, home).device_id
    assert revoke(bclient, home, device).status_code == 200
    fake_clock.advance(days=100)  # credentials gone; revoked 100 days ago
    again = Household(sign_in(business_app, "parent@example.test", PASSWORD), home.child_id)
    assert remove(bclient, again, device).status_code == 204

    fake_clock.advance(days=89)
    run_jobs(services)
    assert ids(db) == [device]  # removed 89 days ago
    fake_clock.advance(days=1, seconds=1)
    run_jobs(services)
    assert ids(db) == []


def test_an_active_device_is_never_purged(
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    device = enroll_new(bclient, home).device_id
    fake_clock.advance(days=400)  # long offline: every credential expired and was deleted
    run_jobs(services)
    assert ids(db) == [device]


def test_daily_usage_rows_are_deleted_with_the_device(
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    device = enroll_new(bclient, home).device_id
    db.execute(
        "INSERT INTO device_daily_usage (device_id, local_date, child_id, used_sec, updated_at)"
        " VALUES (?, '2026-11-29', ?, 60, '2026-11-29T08:00:00.000000Z')",
        (device, home.child_id),
    )
    assert remove(bclient, home, device).status_code == 204
    fake_clock.advance(days=95)
    run_jobs(services)
    assert ids(db) == []  # since US5 (R-68): usage no longer holds the purge back forever
    usage = "SELECT count(*) FROM device_daily_usage WHERE device_id = ?"
    assert db.execute(usage, (device,)).fetchone()[0] == 0


class Referencing:
    """A ``DeviceReferenceChecker`` fake: other data refers to the devices in ``held``."""

    tables = ("other_module_rows",)

    def __init__(self) -> None:
        self.held: set[uuid.UUID] = set()
        self.asked: list[uuid.UUID] = []

    def has_references(self, uow: UnitOfWork, device_id: uuid.UUID) -> bool:
        self.asked.append(device_id)
        return device_id in self.held


@pytest.mark.req("FR-130")  # US8 re-tag (T408)
def test_a_reference_checker_holds_the_purge_back(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    checker = Referencing()
    base: DevicesServices = business_app.state.container.business.devices
    services = DevicesServices(dataclasses.replace(base.ctx, reference_checkers=(checker,)))
    device = enroll_new(bclient, home).device_id
    checker.held.add(uuid.UUID(device))
    assert remove(bclient, home, device).status_code == 204
    fake_clock.advance(days=95)

    run_jobs(services)
    assert ids(db) == [device]
    assert checker.asked == [uuid.UUID(device)]

    checker.held.clear()
    run_jobs(services)
    assert ids(db) == []
