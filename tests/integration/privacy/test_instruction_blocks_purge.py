"""A deletion instruction holds the device purge back (tasks T410, T147; FR-021a, FR-128;
data-model.md ``device_deletion_instructions.device_id``; research R-91).

``device_deletion_instructions`` references ``devices`` with ``ON DELETE CASCADE``. The purge
must wait while an instruction names the device, so the parent can still read its final status:
privacy binds a ``DeviceReferenceChecker`` for the table (the generic inventory in
tests/integration/devices/test_purge_safety.py fails without it once 0009 exists). Once the
request is gone (deleted here directly; its retention is T180 / T419), the device is purged.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.devices.application.services import DevicesServices
from ogk.platform.clock import FakeClock
from ogk.platform.jobs import CancelToken
from tests.api.devices.conftest import Household, device_rows, enroll_new, remove

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-021a", "FR-128")]

ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


def run_purge(services: DevicesServices) -> None:
    services.cleanup.run(CancelToken())
    services.purge.run(CancelToken())


def ids(db: sqlite3.Connection) -> list[str]:
    return [r["id"] for r in device_rows(db)]


def an_instruction(
    db: sqlite3.Connection, home: Household, device_id: str, now: dt.datetime
) -> str:
    """A completed request whose instruction to ``device_id`` was closed ``UNCONFIRMABLE``."""
    request_id = str(uuid.uuid4())
    stamp = now.strftime(ISO)
    db.execute(
        "INSERT INTO data_deletion_requests (id, parent_id, child_id, requested_by_user_id,"
        " scope, server_status, server_completed_at, created_at)"
        " VALUES (?, ?, ?, ?, 'ACTIVITY', 'COMPLETED', ?, ?)",
        (request_id, str(home.session.user_id), home.child_id, str(home.session.user_id), stamp,
         stamp),
    )  # fmt: skip
    db.execute(
        "INSERT INTO device_deletion_instructions (id, deletion_request_id, device_id, status,"
        " closed_at) VALUES (?, ?, ?, 'UNCONFIRMABLE', ?)",
        (str(uuid.uuid4()), request_id, device_id, stamp),
    )
    return request_id


def test_an_instruction_holds_the_purge_until_its_request_is_gone(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    services: DevicesServices = business_app.state.container.business.devices
    device = enroll_new(bclient, home).device_id
    assert remove(bclient, home, device).status_code == 204
    request_id = an_instruction(db, home, device, fake_clock.now())
    fake_clock.advance(days=95)

    run_purge(services)
    assert ids(db) == [device]  # the instruction still names the device

    # As retention deletes it (the app's connections cascade; this test connection has
    # foreign keys off, so the instructions are deleted first).
    db.execute(
        "DELETE FROM device_deletion_instructions WHERE deletion_request_id = ?", (request_id,)
    )
    db.execute("DELETE FROM data_deletion_requests WHERE id = ?", (request_id,))
    run_purge(services)
    assert ids(db) == []
