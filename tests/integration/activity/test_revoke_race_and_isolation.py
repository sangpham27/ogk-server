"""Revoke wins, and events touch nothing else (tasks T354, T150; FR-113, SC-026; research R-59
step 7; spec US5 edge cases).

- A revoke that committed after the request was authenticated but before the write transaction
  is seen inside it: 403 ``DEVICE_REVOKED``, nothing stored.
- Events never change daily usage, remaining quota, policy versions or effective revisions, and
  push nothing.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.shared.domain.errors import PermissionDenied
from tests.acceptance.test_q05_q07_policies import heartbeat
from tests.api.devices.conftest import Household, remove, revoke
from tests.integration.activity.conftest import Device, entries, ingest, outcomes

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-113", "SC-026")]


def counts(db: sqlite3.Connection) -> tuple[int, int]:
    events = db.execute("SELECT count(*) FROM activity_events").fetchone()[0]
    sync = db.execute("SELECT count(*) FROM event_sync_records").fetchone()[0]
    return int(events), int(sync)


@pytest.mark.parametrize("action", [revoke, remove])
def test_a_batch_after_the_revoke_committed_is_refused_and_stores_nothing(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    action: Any,
) -> None:
    # The route authenticated the device; the revoke commits before the write transaction.
    assert action(bclient, home, device.device_id).status_code in {200, 204}
    with pytest.raises(PermissionDenied) as refused:
        ingest(business_app, device, entries(device.event(fake_clock)))
    assert refused.value.code == "DEVICE_REVOKED"
    assert counts(db) == (0, 0)


def test_events_never_change_usage_quota_revisions_or_push(
    business_app: Any,
    bclient: TestClient,
    device: Device,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    assert heartbeat(bclient, device.agent, fake_clock, used_sec=900).status_code == 200

    def snapshot() -> tuple[Any, ...]:
        return (
            db.execute("SELECT * FROM device_daily_usage ORDER BY 1, 2").fetchall(),
            db.execute("SELECT * FROM device_status ORDER BY 1").fetchall(),
            db.execute("SELECT * FROM device_policy_state ORDER BY 1").fetchall(),
            db.execute("SELECT count(*) FROM policy_versions").fetchone(),
            db.execute("SELECT count(*) FROM policy_audit_records").fetchone(),
        )

    before = snapshot()
    stop = device.event(fake_clock, type="app_stop", duration_sec=7200)
    with bclient.websocket_connect("/api/v1/device/ws", headers=device.agent.headers()) as socket:
        assert socket.receive_json()["type"] == "hello"
        result = ingest(business_app, device, entries(stop, stop, dict(stop)))
        assert outcomes(result) == [("ACCEPTED", None)] * 3
        # A probe the server answers with an error: had the upload pushed anything, the push
        # would arrive first.
        probe = {
            "type": "probe",
            "id": str(uuid.uuid4()),
            "ts": "2026-11-29T08:00:00Z",
            "payload": {},
        }
        socket.send_json(probe)
        assert socket.receive_json()["type"] == "error"
    assert snapshot() == before
    beat = heartbeat(bclient, device.agent, fake_clock, used_sec=900)
    assert beat.json()["sync_required"] is False
