"""Event idempotency (tasks T144, T150; FR-052, SC-005, SC-024; research R-23, R-59 step 5).

The contract's dedup key is ``event_id``, unique per device: an ``event_id`` already recorded
for the device is ``DUPLICATE`` on every later upload, whatever its body; two identical events
with different ``event_id``s are both stored; the same ``event_id`` from another device is that
device's own event.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.bootstrap import build_container
from ogk.main import create_app
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from tests.api.devices.conftest import Household
from tests.integration.activity.conftest import (
    Device,
    entries,
    ingest,
    new_device,
    outcomes,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-052", "SC-024")]


def stored(db: sqlite3.Connection, device: Device) -> int:
    query = "SELECT count(*) FROM activity_events WHERE device_id = ?"
    return int(db.execute(query, (device.device_id,)).fetchone()[0])


@pytest.mark.req("SC-005")
def test_the_same_batch_three_times_stores_each_event_once(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    items = entries(
        device.event(fake_clock),
        device.event(fake_clock, type="app_stop", duration_sec=60),
        device.event(fake_clock, type="domain_query", subject="example.org"),
    )
    first = ingest(business_app, device, items)
    assert outcomes(first) == [("ACCEPTED", None)] * 3
    for _ in range(2):
        assert outcomes(ingest(business_app, device, items)) == [("DUPLICATE", None)] * 3
    assert stored(db, device) == 3


def test_rebatched_events_are_duplicate_and_new_ones_are_stored(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    items = entries(*(device.event(fake_clock) for _ in range(4)))
    ingest(business_app, device, items[:2])
    fresh = entries(device.event(fake_clock))
    result = ingest(business_app, device, [items[3], items[1], *fresh, items[2], items[0]])
    assert outcomes(result) == [
        ("ACCEPTED", None),
        ("DUPLICATE", None),
        ("ACCEPTED", None),
        ("ACCEPTED", None),
        ("DUPLICATE", None),
    ]
    assert [r.event_id for r in result.results] == [
        items[3][0],
        items[1][0],
        fresh[0][0],
        items[2][0],
        items[0][0],
    ]
    assert stored(db, device) == 5


def test_a_known_event_id_with_another_body_is_duplicate_and_changes_nothing(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    event_id = uuid.uuid4()
    ingest(business_app, device, [(event_id, device.event(fake_clock, subject="first.exe"))])
    before = db.execute("SELECT * FROM activity_events").fetchall()
    changed = device.event(fake_clock, subject="second.exe", window_title="x")
    assert outcomes(ingest(business_app, device, [(event_id, changed)])) == [("DUPLICATE", None)]
    assert db.execute("SELECT * FROM activity_events").fetchall() == before


def test_identical_events_with_their_own_event_ids_are_both_stored(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    same = device.event(fake_clock)
    assert outcomes(ingest(business_app, device, entries(same, dict(same)))) == [
        ("ACCEPTED", None),
        ("ACCEPTED", None),
    ]
    assert stored(db, device) == 2


def test_uniqueness_is_per_device(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    first, second = new_device(bclient, home), new_device(bclient, home)
    event_id = uuid.uuid4()
    assert outcomes(ingest(business_app, first, [(event_id, first.event(fake_clock))])) == [
        ("ACCEPTED", None)
    ]
    assert outcomes(ingest(business_app, second, [(event_id, second.event(fake_clock))])) == [
        ("ACCEPTED", None)
    ]
    assert (stored(db, first), stored(db, second)) == (1, 1)


def test_a_rejected_event_is_not_recorded_so_a_corrected_resend_is_stored(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    event_id = uuid.uuid4()
    wrong = device.event(fake_clock, subject="Minecraft.exe")
    assert outcomes(ingest(business_app, device, [(event_id, wrong)])) == [
        ("REJECTED", "INVALID_SUBJECT")
    ]
    assert outcomes(ingest(business_app, device, [(event_id, device.event(fake_clock))])) == [
        ("ACCEPTED", None)
    ]
    assert stored(db, device) == 1


def test_records_survive_an_app_restart(
    business_app: Any,
    device: Device,
    *,
    fake_clock: FakeClock,
    fast_hasher: Any,
    settings: Settings,
    db: sqlite3.Connection,
) -> None:
    items = entries(device.event(fake_clock), device.event(fake_clock))
    ingest(business_app, device, items)
    again = create_app(settings, build_container(settings, clock=fake_clock, hasher=fast_hasher))
    with TestClient(again, base_url="https://testserver"):
        assert outcomes(ingest(again, device, items)) == [("DUPLICATE", None)] * 2
    assert stored(db, device) == 2


def test_concurrent_uploads_of_the_same_events_store_them_once(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    items = entries(*(device.event(fake_clock) for _ in range(50)))
    results: list[list[tuple[str, str | None]]] = []
    start = threading.Barrier(4)

    def upload() -> None:
        start.wait()
        results.append(outcomes(ingest(business_app, device, items)))

    threads = [threading.Thread(target=upload) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == 4
    accepted = sorted(r.count(("ACCEPTED", None)) for r in results)
    assert accepted == [0, 0, 0, 50]  # one upload stores everything, the others see DUPLICATE
    assert stored(db, device) == 50
