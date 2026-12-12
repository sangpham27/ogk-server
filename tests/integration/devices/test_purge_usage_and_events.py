"""The device purge deletes the device's usage and activity with it (tasks T360, T361; FR-021a,
FR-078; research R-68, R-67; PRIVACY.md 90-day promise).

Since US3 a REVOKED or REMOVED device with daily usage rows was never purged. Now, when a device
is due (``coalesce(removed_at, revoked_at) + 90 d < now``), the purge deletes its
``device_daily_usage``, ``activity_events`` and ``event_sync_records`` rows and then the device,
in one transaction. Credentials and the other bound reference checkers still make it wait. Each
run writes one structured log entry (actor ``SYSTEM``, origin ``job:purge_removed_devices``,
run time, counts; no address, no content).
"""

from __future__ import annotations

import dataclasses
import json
import logging
import sqlite3
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.devices.application.services import DevicesServices
from ogk.platform.clock import FakeClock
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken
from ogk.platform.logging import JsonFormatter
from tests.acceptance.test_q05_q07_policies import heartbeat
from tests.api.devices.conftest import Household, remove, revoke
from tests.integration.activity.conftest import Device, entries, ingest, new_device

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-021a", "FR-078")]

TABLES = ("device_daily_usage", "activity_events", "event_sync_records")


def rows(db: sqlite3.Connection, device: Device) -> dict[str, int]:
    counts = {}
    for table in (*TABLES, "devices"):
        column = "id" if table == "devices" else "device_id"
        query = f"SELECT count(*) FROM {table} WHERE {column} = ?"  # noqa: S608 - fixed names
        counts[table] = int(db.execute(query, (device.device_id,)).fetchone()[0])
    return counts


def with_data(app: Any, client: TestClient, home: Household, clock: FakeClock) -> Device:
    device = new_device(client, home)
    assert heartbeat(client, device.agent, clock, used_sec=600).status_code == 200
    ingest(app, device, entries(device.event(clock), device.event(clock, subject="game.exe")))
    return device


FULL = {"device_daily_usage": 1, "activity_events": 2, "event_sync_records": 2, "devices": 1}
GONE = dict.fromkeys(FULL, 0)


def run_jobs(services: DevicesServices) -> None:
    services.cleanup.run(CancelToken())
    services.purge.run(CancelToken())


@pytest.fixture
def services(business_app: Any) -> DevicesServices:
    devices: DevicesServices = business_app.state.container.business.devices
    return devices


@pytest.mark.parametrize("action", [revoke, remove])
def test_a_due_device_is_purged_with_its_usage_and_activity(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    action: Any,
) -> None:
    device = with_data(business_app, bclient, home, fake_clock)
    assert rows(db, device) == FULL
    assert action(bclient, home, device.device_id).status_code in {200, 204}
    fake_clock.advance(days=95)
    run_jobs(services)
    assert rows(db, device) == GONE


def test_a_device_inside_the_90_days_keeps_everything(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    device = with_data(business_app, bclient, home, fake_clock)
    assert remove(bclient, home, device.device_id).status_code == 204
    fake_clock.advance(days=89)
    run_jobs(services)
    assert rows(db, device) == FULL
    fake_clock.advance(days=6)  # past 90 days and past the credentials' revocation-list window
    run_jobs(services)
    assert rows(db, device) == GONE


def test_active_devices_and_other_devices_are_untouched(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    removed = with_data(business_app, bclient, home, fake_clock)
    active = with_data(business_app, bclient, home, fake_clock)
    assert remove(bclient, home, removed.device_id).status_code == 204
    fake_clock.advance(days=400)
    run_jobs(services)
    assert rows(db, removed) == GONE
    assert rows(db, active) == FULL  # an ACTIVE device is never purged, whatever its age


def test_credentials_still_make_a_revoked_device_wait(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    device = with_data(business_app, bclient, home, fake_clock)
    assert revoke(bclient, home, device.device_id).status_code == 200
    fake_clock.advance(days=95)
    services.purge.run(CancelToken())  # cleanup_auth has not yet deleted the credentials
    assert rows(db, device) == FULL
    run_jobs(services)
    assert rows(db, device) == GONE


class Referencing:
    """Other data (commands, privacy, child requests) refers to the devices in ``held``."""

    tables = ("other_module_rows",)

    def __init__(self) -> None:
        self.held: set[uuid.UUID] = set()

    def has_references(self, uow: UnitOfWork, device_id: uuid.UUID) -> bool:
        return device_id in self.held


def test_a_reference_checker_still_makes_it_wait(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    checker = Referencing()
    held = DevicesServices(dataclasses.replace(services.ctx, reference_checkers=(checker,)))
    device = with_data(business_app, bclient, home, fake_clock)
    checker.held.add(uuid.UUID(device.device_id))
    assert remove(bclient, home, device.device_id).status_code == 204
    fake_clock.advance(days=95)
    run_jobs(held)
    assert rows(db, device) == FULL
    checker.held.clear()
    run_jobs(held)
    assert rows(db, device) == GONE


def test_a_failure_part_way_deletes_nothing(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    class Failing:
        tables = ("other_module_rows",)

        def erase(self, uow: UnitOfWork, device_id: uuid.UUID) -> dict[str, int]:
            raise RuntimeError("the disk is full")  # after usage and activity were deleted

    erasers = (*services.ctx.data_erasers, Failing())
    failing = DevicesServices(dataclasses.replace(services.ctx, data_erasers=erasers))
    device = with_data(business_app, bclient, home, fake_clock)
    assert remove(bclient, home, device.device_id).status_code == 204
    fake_clock.advance(days=95)
    services.cleanup.run(CancelToken())
    with pytest.raises(RuntimeError):
        failing.purge.run(CancelToken())
    assert rows(db, device) == FULL


@pytest.fixture
def logs() -> Iterator[list[logging.LogRecord]]:
    records: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler, root = Keep(logging.DEBUG), logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield records
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def test_each_run_writes_one_log_entry_without_address_or_content(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    services: DevicesServices,
    fake_clock: FakeClock,
    logs: list[logging.LogRecord],
) -> None:
    device = with_data(business_app, bclient, home, fake_clock)
    assert remove(bclient, home, device.device_id).status_code == 204
    fake_clock.advance(days=95)
    run_jobs(services)
    lines = [json.loads(JsonFormatter().format(r)) for r in logs if r.msg == "purge run"]
    assert len(lines) == 1
    (line,) = lines
    assert line["job"] == "purge_removed_devices"
    assert line["details"] == {
        "actor": "SYSTEM",
        "origin": "job:purge_removed_devices",
        "run_at": fake_clock.now().isoformat(),
        "deleted_devices": 1,
        "deleted_usage_rows": 1,
        "deleted_events": 2,
        "deleted_sync_records": 2,
    }
    text = json.dumps(line)
    assert "game.exe" not in text
    assert not any(word in text.lower() for word in ("address", "client_ip", "remote"))
