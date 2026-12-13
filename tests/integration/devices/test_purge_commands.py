"""The device purge deletes a due device's commands through the commands eraser (tasks T160,
T167, moved to group (b) with migration 0008 on 2026-12-13; FR-021a, FR-078; research R-78).

``remote_commands`` references ``devices``, so the purge-safety rule (US5, R-68) needs a bound
checker or eraser in the same change as the table. Commands are covered by the 90-day promise
(they never hold a purge back), so ``commands`` binds a ``DeviceDataEraser``: the purge deletes
the device's commands explicitly, inside its transaction and before the device row, never by
the foreign-key cascade. The purge's log entry keeps its fields (US5); its total ``count``
includes the deleted commands. Command rows are written directly here: the issuing routes come
with group (d).
"""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
import uuid
from collections.abc import Iterator
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from ogk.bootstrap import PORT_BINDINGS
from ogk.modules.devices.application.ports import DeviceDataEraser
from ogk.modules.devices.application.services import DevicesServices
from ogk.platform.clock import FakeClock
from ogk.platform.jobs import CancelToken
from tests.api.devices.conftest import Household, remove, revoke
from tests.integration.activity.conftest import new_device

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-021a", "FR-078")]

ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


def add_commands(db: sqlite3.Connection, device_id: str, clock: FakeClock, count: int) -> None:
    parent_id = db.execute("SELECT parent_id FROM devices WHERE id = ?", (device_id,)).fetchone()[0]
    created = clock.now()
    for seq in range(1, count + 1):
        db.execute(
            "INSERT INTO remote_commands (id, parent_id, device_id, type, grant_minutes, seq,"
            " status, origin, created_at, expires_at) VALUES (?, ?, ?, 'LOCK', NULL, ?,"
            " 'PENDING', 'PARENT', ?, ?)",
            (
                str(uuid.uuid4()),
                parent_id,
                device_id,
                seq,
                created.strftime(ISO),
                (created + dt.timedelta(minutes=10)).strftime(ISO),
            ),
        )
    db.commit()


def commands_of(db: sqlite3.Connection, device_id: str) -> int:
    query = "SELECT count(*) FROM remote_commands WHERE device_id = ?"
    return int(db.execute(query, (device_id,)).fetchone()[0])


@pytest.fixture
def services(business_app: Any) -> DevicesServices:
    devices: DevicesServices = business_app.state.container.business.devices
    return devices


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


def run_jobs(services: DevicesServices) -> None:
    services.cleanup.run(CancelToken())
    services.purge.run(CancelToken())


def test_commands_bind_an_eraser_for_their_table() -> None:
    erasers = cast(tuple[DeviceDataEraser, ...], PORT_BINDINGS[DeviceDataEraser])
    assert [e for e in erasers if "remote_commands" in e.tables]


@pytest.mark.parametrize("action", [revoke, remove])
def test_a_due_device_is_purged_with_its_commands_by_the_eraser(  # noqa: PLR0917 - fixtures
    bclient: TestClient,
    home: Household,
    services: DevicesServices,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    logs: list[logging.LogRecord],
    action: Any,
) -> None:
    device = new_device(bclient, home)
    other = new_device(bclient, home)
    add_commands(db, device.device_id, fake_clock, 2)
    add_commands(db, other.device_id, fake_clock, 1)
    assert action(bclient, home, device.device_id).status_code in {200, 204}
    fake_clock.advance(days=95)
    run_jobs(services)
    assert commands_of(db, device.device_id) == 0
    assert commands_of(db, other.device_id) == 1  # an ACTIVE device keeps its commands
    (line,) = [r for r in logs if r.msg == "purge run"]
    count = cast(int, line.__dict__["count"])
    assert count == 1 + 2  # the device and its two commands (no usage, no events)


def test_a_device_inside_the_90_days_keeps_its_commands(
    bclient: TestClient,
    home: Household,
    services: DevicesServices,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    device = new_device(bclient, home)
    add_commands(db, device.device_id, fake_clock, 2)
    assert remove(bclient, home, device.device_id).status_code == 204
    fake_clock.advance(days=89)
    run_jobs(services)
    assert commands_of(db, device.device_id) == 2
