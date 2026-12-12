"""A 500-event batch is ingested within 0.5 s p95 (task T363; FR-052, FR-112, SC-024;
research R-63).

100 batches of 500 valid events of mixed types go through the app (route, envelope checks,
per-event validation, 500 encryptions and 500 blind indexes, one commit), from four devices so
that no device passes its 30-batches-in-10-minutes limit. Wall clock per request; RSS growth over
the run; bytes per event from the database size growth after a WAL checkpoint. The values go to
the ``event_batch_time`` and ``event_batch_footprint`` reports; the VPS smoke (T366) records one
batch's time on the 1 GiB droplet.
"""

from __future__ import annotations

import datetime as dt
import gc
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.api.device.test_event_batches import Uploader
from tests.api.devices.conftest import Household
from tests.integration.activity.conftest import stamp
from tests.perf.harness import Measurement, rss_bytes, stopwatch

pytestmark = [pytest.mark.perf, pytest.mark.req("FR-052", "FR-112", "SC-024")]

DEVICES = 4
ROUNDS = 25  # batches per device: 100 in all
EVENTS = 500
LIMIT_SEC = 0.5
RSS_LIMIT_MIB = 32
MIB = 1024 * 1024

MIX = (
    ("app_start", "minecraft.exe", 0),
    ("app_stop", "minecraft.exe", 1800),
    ("domain_query", "example.org", 0),
    ("blocked_app", "game.exe", 0),
    ("blocked_domain", "example.net", 0),
    ("quota_warning", "", 0),
    ("locked", "minecraft.exe", 0),
    ("unlock_request", "", 0),
    ("override_granted", "", 0),
)


def batch(uploader: Uploader, clock: FakeClock, offset: int) -> dict[str, Any]:
    now = clock.now()
    events = []
    for n in range(EVENTS):
        kind, subject, duration = MIX[n % len(MIX)]
        ts = stamp(now - dt.timedelta(seconds=offset * EVENTS + n))
        event = uploader.event(clock, type=kind, subject=subject, duration_sec=duration, ts=ts)
        events.append({"event_id": str(uuid.uuid4()), "event": event})
    return {"batch_id": str(uuid.uuid4()), "events": events}


def database_size(db: sqlite3.Connection, path: Path) -> int:
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return path.stat().st_size


def test_100_batches_of_500_events_within_half_a_second_p95(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    migrated_db: Path,
) -> None:
    uploaders = [Uploader(bclient, home) for _ in range(DEVICES)]
    bodies = [
        [batch(u, fake_clock, d * ROUNDS + r) for r in range(ROUNDS)]
        for d, u in enumerate(uploaders)
    ]
    timing = Measurement(
        "event_batch_time",
        unit="s",
        clock="wall",
        limit=LIMIT_SEC,
        description="POST /device/event-batches with 500 valid mixed events (R-63)",
    )
    # Warm up the route once, outside the measurement (imports, first statements).
    assert uploaders[0].post(batch(uploaders[0], fake_clock, 10_000)).status_code == 200
    gc.collect()
    size_before, rss_before = database_size(db, migrated_db), rss_bytes()
    for r in range(ROUNDS):
        for d, uploader in enumerate(uploaders):
            with stopwatch() as elapsed:
                response = uploader.post(bodies[d][r])
            assert response.status_code == 200, response.text
            assert response.json()["summary"]["accepted"] == EVENTS
            timing.record(elapsed(), device=d, round=r)
        fake_clock.advance(seconds=20)  # 25 rounds: 500 s, inside the token life and the limit
    gc.collect()
    rss_grown = (rss_bytes() - rss_before) / MIB
    stored = DEVICES * ROUNDS * EVENTS
    per_event = (database_size(db, migrated_db) - size_before) / stored
    footprint = Measurement(
        "event_batch_footprint",
        unit="MiB",
        clock="wall",
        limit=RSS_LIMIT_MIB,
        description="RSS growth over 100 batches; database bytes per stored event (R-63)",
    )
    footprint.record(round(rss_grown, 2), events=stored, bytes_per_event=round(per_event, 1))
    timing.write()
    footprint.write()
    summary = timing.summary()
    assert summary["n"] == DEVICES * ROUNDS
    assert summary["p95"] <= LIMIT_SEC, summary
    assert rss_grown <= RSS_LIMIT_MIB, rss_grown
    count = db.execute("SELECT count(*) FROM activity_events").fetchone()[0]
    assert count == stored + EVENTS
