"""A child's time-zone change re-anchors its devices' policy (tasks T322, T323; edge case "Time
zone change"; FR-097; R-33).

- Changing the child's ``time_zone`` raises the effective revision of each of the child's ACTIVE
  devices by exactly one, in the same transaction as the change (an override device included,
  its document carries the zone too); REVOKED devices and other children's devices are not
  raised. The next heartbeat answers ``sync_required`` and the fetched document carries the new
  ``time_zone``, so the agent re-anchors the schedule bitmap; ``policy.updated`` is pushed after
  the commit.
- A change of another field, or the same zone again, raises nothing.
- The usage day follows the new zone: today's usage on the device read model is read for the
  child's local date in the new zone.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API, create_child
from tests.api.device.test_device_policy import Device, enrolled, fetch
from tests.api.devices.conftest import Household, get_device, revoke
from tests.api.policies.conftest import content, publish_override
from tests.ws.conftest import WS, beat_payload, frame

pytestmark = [pytest.mark.api, pytest.mark.req("FR-097")]


def revision(db: sqlite3.Connection, device: Device) -> int:
    row = db.execute(
        "SELECT effective_revision FROM device_policy_state WHERE device_id = ?",
        (device.device_id,),
    ).fetchone()
    return 1 if row is None else int(row[0])


def change_child(client: TestClient, home: Household, child_id: str, **fields: Any) -> Any:
    current = client.get(f"{API}/children/{child_id}", headers=home.session.headers())
    assert current.status_code == 200, current.text
    return client.patch(
        f"{API}/children/{child_id}",
        json={**fields, "version": current.json()["version"]},
        headers=home.session.headers(),
    )


def document(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    decoded: dict[str, Any] = json.loads(base64.b64decode(response.json()["document"]))
    return decoded


def heartbeat(client: TestClient, device: Device, clock: FakeClock, applied: int) -> Any:
    return client.post(
        f"{API}/device/heartbeats",
        json={
            "applied_effective_revision": applied,
            "state": "ACTIVE",
            "agent_version": "1.0.0-sim",
            "usage": {"local_date": clock.now().date().isoformat(), "used_sec": 0},
        },
        headers=device.headers(),
    )


def test_a_time_zone_change_raises_each_active_device_by_one(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    plain, overridden, revoked = (enrolled(bclient, home) for _ in range(3))
    for d in (plain, overridden, revoked):
        assert document(fetch(bclient, d))["time_zone"] == "Europe/Berlin"
    assert publish_override(bclient, home, overridden.device_id, 0, content()).status_code == 201
    assert revoke(bclient, home, revoked.device_id).status_code == 200
    other_child = create_child(bclient, home.session, display_name="Other")
    assert other_child.status_code == 201
    elsewhere = enrolled(bclient, Household(home.session, other_child.json()["id"]))
    before = {d.device_id: revision(db, d) for d in (plain, overridden, revoked, elsewhere)}

    changed = change_child(bclient, home, home.child_id, time_zone="America/New_York")
    assert changed.status_code == 200, changed.text

    after = {d.device_id: revision(db, d) for d in (plain, overridden, revoked, elsewhere)}
    assert after[plain.device_id] == before[plain.device_id] + 1
    assert after[overridden.device_id] == before[overridden.device_id] + 1
    assert after[revoked.device_id] == before[revoked.device_id]
    assert after[elsewhere.device_id] == before[elsewhere.device_id]

    for d in (plain, overridden):
        beat = heartbeat(bclient, d, fake_clock, before[d.device_id]).json()
        assert (beat["sync_required"], beat["latest_effective_revision"]) == (
            True,
            after[d.device_id],
        )
        fetched = document(fetch(bclient, d))
        assert fetched["time_zone"] == "America/New_York"
        assert fetched["effective_revision"] == after[d.device_id]


def test_other_changes_and_the_same_zone_raise_nothing(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device = enrolled(bclient, home)
    assert fetch(bclient, device).status_code == 200
    assert change_child(bclient, home, home.child_id, display_name="Renamed").status_code == 200
    assert change_child(bclient, home, home.child_id, time_zone="Europe/Berlin").status_code == 200
    assert revision(db, device) == 1


def test_the_change_is_pushed_after_commit(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    assert fetch(bclient, device).status_code == 200
    with bclient.websocket_connect(WS, headers=device.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert change_child(bclient, home, home.child_id, time_zone="Asia/Tokyo").status_code == 200
        # The push is posted before the PATCH returns; a heartbeat sent now is answered after it,
        # so a missing push fails here instead of waiting.
        ws.send_json(frame("heartbeat", beat_payload(fake_clock, applied=1)))
        pushed = ws.receive_json()
        assert (pushed["type"], pushed["payload"]) == ("policy.updated", {"effective_revision": 2})
        assert ws.receive_json()["type"] == "heartbeat.ack"


def used_today(client: TestClient, home: Household, device: Device) -> Any:
    return get_device(client, home, device.device_id).json()["connectivity"]["used_today_sec"]


def test_the_usage_day_follows_the_new_zone(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    # 2026-11-29 08:00 UTC: Berlin 09:00 on the 29th, Honolulu 22:00 on the 28th.
    assert fake_clock.now() == dt.datetime(2026, 11, 29, 8, 0, tzinfo=dt.UTC)
    device = enrolled(bclient, home)
    beat = bclient.post(
        f"{API}/device/heartbeats",
        json={
            "applied_effective_revision": 0,
            "state": "ACTIVE",
            "agent_version": "1.0.0-sim",
            "usage": {"local_date": "2026-11-29", "used_sec": 100},
            "usage_backfill": [{"local_date": "2026-11-28", "used_sec": 500}],
        },
        headers=device.headers(),
    )
    assert beat.status_code == 200, beat.text
    stored = db.execute(
        "SELECT local_date, used_sec FROM device_daily_usage WHERE device_id = ?",
        (device.device_id,),
    ).fetchall()
    assert sorted((str(d), int(u)) for d, u in stored) == [("2026-11-28", 500), ("2026-11-29", 100)]
    assert used_today(bclient, home, device) == 100  # Berlin: the 29th
    moved = change_child(bclient, home, home.child_id, time_zone="Pacific/Honolulu")
    assert moved.status_code == 200, moved.text
    assert moved.json()["time_zone"] == "Pacific/Honolulu"
    assert used_today(bclient, home, device) == 500  # Honolulu: the 28th
