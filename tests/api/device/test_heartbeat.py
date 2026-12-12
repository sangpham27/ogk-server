"""``POST /device/heartbeats``, the REST fallback (task T315; US3.14, US3.17 - US3.19; FR-093 -
FR-095; R-44, R-45; agent-sync-protocol §6).

- The result: ``sync_required`` is true exactly when the device's effective revision is above
  the ``applied_effective_revision`` it reports; ``latest_effective_revision`` is that revision;
  no commands or deletion instructions yet; ``next_heartbeat_sec`` 60.
- A signing-key rotation counts as behind: a device whose cached document was signed under
  another key id is raised by one, so a heartbeat-only agent learns ``sync_required``, fetches,
  and gets a new revision and ETag verifiable with the new key.
- ``usage`` and ``usage_backfill`` are stored per device and child-local day. FR-095, both halves:
  (1) entries dated before today - 7 or after today + 1 are dropped silently and the heartbeat is
  200 with its valid entries and connectivity stored; (2) one entry outside 0 - 86 400 s, or more
  than 7 backfill entries, makes the whole heartbeat 422 ``VALIDATION_FAILED`` with
  ``details[].field`` naming it, and nothing from it is stored, connectivity included.
- Heartbeats are telemetry, not audited changes: no audit record is written, and a request
  without a resolvable client address is served (503 applies only to audited writes, R-14).
- Access: device token only; 403 ``DEVICE_REVOKED`` for a revoked device, 401 ``TOKEN_EXPIRED``
  first.
"""

from __future__ import annotations

import base64
import datetime as dt
import sqlite3
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.platform.security.signing import verify_signature
from tests._support.accounts import API
from tests.api.device.test_device_policy import Device, enrolled, fetch, rotated_app
from tests.api.devices.conftest import Household, revoke
from tests.api.policies.conftest import content, count, no_address_client, publish

pytestmark = [pytest.mark.api, pytest.mark.req("FR-093", "FR-094", "FR-095")]

HEARTBEATS = f"{API}/device/heartbeats"
BERLIN = ZoneInfo("Europe/Berlin")


def today(clock: FakeClock) -> dt.date:
    return clock.now().astimezone(BERLIN).date()


def day(clock: FakeClock, offset: int) -> str:
    return (today(clock) + dt.timedelta(days=offset)).isoformat()


def body(
    clock: FakeClock,
    *,
    applied: int = 0,
    used: int = 0,
    backfill: list[dict[str, Any]] | None = None,
    state: str = "ACTIVE",
) -> dict[str, Any]:
    sent: dict[str, Any] = {
        "applied_effective_revision": applied,
        "state": state,
        "agent_version": "1.0.0-sim",
        "usage": {"local_date": day(clock, 0), "used_sec": used},
    }
    if backfill is not None:
        sent["usage_backfill"] = backfill
    return sent


def beat(client: TestClient, device: Device, sent: dict[str, Any]) -> Any:
    return client.post(HEARTBEATS, json=sent, headers=device.headers())


def usage(db: sqlite3.Connection, device: Device) -> dict[str, int]:
    rows = db.execute(
        "SELECT local_date, used_sec FROM device_daily_usage WHERE device_id = ?",
        (device.device_id,),
    )
    return {str(d): int(s) for d, s in rows}


def status(db: sqlite3.Connection, device: Device) -> tuple[Any, ...]:
    row = db.execute(
        "SELECT last_heartbeat_at, reported_state, applied_effective_revision FROM device_status"
        " WHERE device_id = ?",
        (device.device_id,),
    ).fetchone()
    return tuple(row)


# ----------------------------------------------------------------------------- result
def test_sync_required_follows_the_revision_the_device_reports(
    bclient: TestClient, home: Household, fake_clock: FakeClock, contract: Any
) -> None:
    device = enrolled(bclient, home)
    first = contract.assert_matches(beat(bclient, device, body(fake_clock)), "HeartbeatResult", 200)
    assert (first["sync_required"], first["latest_effective_revision"]) == (True, 1)
    assert (first["commands"], first["deletion_instructions"]) == ([], [])
    assert first["next_heartbeat_sec"] == 60

    current = beat(bclient, device, body(fake_clock, applied=1)).json()
    assert (current["sync_required"], current["latest_effective_revision"]) == (False, 1)

    assert publish(bclient, home, 1, content(weekday_quota_min=30)).status_code == 201
    behind = beat(bclient, device, body(fake_clock, applied=1)).json()
    assert (behind["sync_required"], behind["latest_effective_revision"]) == (True, 2)
    caught_up = beat(bclient, device, body(fake_clock, applied=2)).json()
    assert caught_up["sync_required"] is False


def test_a_key_rotation_makes_a_heartbeat_only_agent_fetch_a_new_revision(
    bclient: TestClient,
    home: Household,
    *,
    settings: Settings,
    fake_clock: FakeClock,
    fast_hasher: Any,
) -> None:
    device = enrolled(bclient, home)
    old = fetch(bclient, device)
    assert old.headers["ETag"] == '"rev-1"'
    assert beat(bclient, device, body(fake_clock, applied=1)).json()["sync_required"] is False

    app = rotated_app(settings, fake_clock, fast_hasher, "k2")
    with TestClient(app, base_url="https://testserver") as client:
        result = beat(client, device, body(fake_clock, applied=1)).json()
        assert (result["sync_required"], result["latest_effective_revision"]) == (True, 2)
        fresh = fetch(client, device, **{"If-None-Match": old.headers["ETag"]})
        assert fresh.status_code == 200, fresh.text
        assert fresh.headers["ETag"] == '"rev-2"'
        envelope = fresh.json()
        new_key = app.state.container.business.signer.public_key_raw()
        assert envelope["signing_key_id"] == "k2"
        assert verify_signature(
            new_key,
            base64.b64decode(envelope["signature"]),
            base64.b64decode(envelope["document"]),
        )
        settled = beat(client, device, body(fake_clock, applied=2)).json()
        assert (settled["sync_required"], settled["latest_effective_revision"]) == (False, 2)


# ----------------------------------------------------------------------------- usage
@pytest.mark.req("FR-113")  # reused by US5 (T351)
def test_usage_and_backfill_are_stored_per_device_and_day(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    device, other = enrolled(bclient, home), enrolled(bclient, home)
    backfill = [{"local_date": day(fake_clock, -n), "used_sec": 100 * n} for n in range(1, 8)]
    assert beat(bclient, device, body(fake_clock, used=600, backfill=backfill)).status_code == 200
    assert beat(bclient, device, body(fake_clock, used=300)).status_code == 200  # lower: kept
    assert beat(bclient, other, body(fake_clock, used=42)).status_code == 200
    stored = usage(db, device)
    assert stored[day(fake_clock, 0)] == 600
    assert len(stored) == 8
    assert stored[day(fake_clock, -7)] == 700
    assert usage(db, other) == {day(fake_clock, 0): 42}


def test_entries_outside_the_window_are_dropped_and_the_rest_is_stored(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    device = enrolled(bclient, home)
    backfill = [
        {"local_date": day(fake_clock, -8), "used_sec": 1},
        {"local_date": day(fake_clock, -7), "used_sec": 2},
        {"local_date": day(fake_clock, 1), "used_sec": 3},
        {"local_date": day(fake_clock, 2), "used_sec": 4},
    ]
    response = beat(bclient, device, body(fake_clock, used=900, backfill=backfill, state="IDLE"))
    assert response.status_code == 200, response.text
    assert usage(db, device) == {
        day(fake_clock, 0): 900,
        day(fake_clock, -7): 2,
        day(fake_clock, 1): 3,
    }
    assert status(db, device)[1:] == ("IDLE", 0)


@pytest.mark.parametrize(
    ("used", "backfill", "field"),
    [
        (-1, [], "usage.used_sec"),
        (86_401, [], "usage.used_sec"),
        (10, [{"offset": -1, "used_sec": 86_401}], "usage_backfill[0].used_sec"),
        (
            10,
            [{"offset": -1, "used_sec": 5}, {"offset": -2, "used_sec": -5}],
            "usage_backfill[1].used_sec",
        ),
        (10, [{"offset": -n, "used_sec": 5} for n in range(1, 9)], "usage_backfill"),
    ],
)
def test_one_invalid_entry_refuses_the_whole_heartbeat_and_stores_nothing(
    bclient: TestClient,
    home: Household,
    *,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    contract: Any,
    used: int,
    backfill: list[dict[str, int]],
    field: str,
) -> None:
    device = enrolled(bclient, home)
    assert beat(bclient, device, body(fake_clock, used=60, applied=1)).status_code == 200
    before = (usage(db, device), status(db, device))
    fake_clock.advance(minutes=1)
    entries = [
        {"local_date": day(fake_clock, e["offset"]), "used_sec": e["used_sec"]} for e in backfill
    ]
    refused = beat(
        bclient, device, body(fake_clock, used=used, backfill=entries, state="LOCKED", applied=2)
    )
    error = contract.assert_error(refused, 422, "VALIDATION_FAILED")
    assert [d["field"] for d in error["details"]] == [field]
    assert (usage(db, device), status(db, device)) == before


def test_unknown_fields_are_refused(
    bclient: TestClient, home: Household, fake_clock: FakeClock, contract: Any
) -> None:
    device = enrolled(bclient, home)
    sent = {**body(fake_clock), "offline_mode": True}
    contract.assert_error(beat(bclient, device, sent), 422, "VALIDATION_FAILED")


# ----------------------------------------------------------------------------- audit and access
def test_heartbeats_are_not_audited_and_need_no_client_address(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    device = enrolled(bclient, home)
    tables = ("policy_audit_records", "household_audit_records", "security_events")
    before = {t: count(db, t) for t in tables}
    assert beat(bclient, device, body(fake_clock, used=60)).status_code == 200
    with no_address_client(business_app) as blind:
        response = blind.post(HEARTBEATS, json=body(fake_clock, used=120), headers=device.headers())
    assert response.status_code == 200, response.text
    assert usage(db, device) == {day(fake_clock, 0): 120}
    assert {t: count(db, t) for t in tables} == before


def test_only_an_active_device_token_is_served(
    bclient: TestClient, home: Household, fake_clock: FakeClock, contract: Any
) -> None:
    device = enrolled(bclient, home)
    for headers in (home.session.headers(), {}):
        response = bclient.post(HEARTBEATS, json=body(fake_clock), headers=headers)
        contract.assert_error(response, 401, "UNAUTHENTICATED")
    assert revoke(bclient, home, device.device_id).status_code == 200
    contract.assert_error(beat(bclient, device, body(fake_clock)), 403, "DEVICE_REVOKED")
    fake_clock.advance(minutes=16)
    contract.assert_error(beat(bclient, device, body(fake_clock)), 401, "TOKEN_EXPIRED")
