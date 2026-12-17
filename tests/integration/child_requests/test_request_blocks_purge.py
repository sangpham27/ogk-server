"""A child request holds the device purge back (tasks T430, T431; FR-021a, FR-137;
data-model.md ``child_requests.device_id``; research R-101).

``child_requests`` references ``devices`` with ``ON DELETE CASCADE``. The purge must wait while a
request names the device, so the parent keeps the request's 90-day history: child_requests binds
a ``DeviceReferenceChecker`` for the table (the generic inventory in
tests/integration/devices/test_purge_safety.py, built from the schema, fails without it once
0010 exists). Once the request is gone (deleted here directly; its retention is T209), the device
is purged.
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
from tests.api.devices.conftest import Household, enroll_new, remove
from tests.integration.privacy.test_instruction_blocks_purge import ids, run_purge

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-021a", "FR-137")]

ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


def a_request(db: sqlite3.Connection, home: Household, device_id: str, now: dt.datetime) -> str:
    """A rejected request from ``device_id``."""
    request_id = str(uuid.uuid4())
    stamp = now.strftime(ISO)
    db.execute(
        "INSERT INTO child_requests (id, parent_id, child_id, device_id, type, status,"
        " created_at, decided_by_user_id, decided_at)"
        " VALUES (?, ?, ?, ?, 'ADDITIONAL_TIME', 'REJECTED', ?, ?, ?)",
        (request_id, str(home.session.user_id), home.child_id, device_id, stamp,
         str(home.session.user_id), stamp),
    )  # fmt: skip
    return request_id


@pytest.mark.red(story="US10", task="T431")
def test_a_request_holds_the_purge_until_it_is_gone(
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
    request_id = a_request(db, home, device, fake_clock.now())
    fake_clock.advance(days=95)

    run_purge(services)
    assert ids(db) == [device]  # the request still names the device

    db.execute("DELETE FROM child_requests WHERE id = ?", (request_id,))
    run_purge(services)
    assert ids(db) == []
