"""Ingestion rules (tasks T145, T150; FR-053, FR-053a, FR-054, FR-112; research R-58, R-59).

- Partial batches: valid events are stored, invalid ones reported by ``event_id``.
- Commit before the answer: a failure after the inserts stores nothing and answers nothing.
- Late and out-of-order events keep their own ``ts``; past the retention floor they are
  ``DISCARDED`` (recorded, so a resend is ``DUPLICATE``).
- Results come in request order, with the summary counts.
- The subject is stored as ``subject_enc`` (AES-GCM, AAD ``activity_events.subject``) and
  ``subject_index`` (HMAC over ``activity.subject\\0`` + subject): both NULL for an empty subject
  (data-model.md §3.6 ``activity_events.subject_enc``, ``activity_events.subject_index``).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import sqlite3
import uuid
from typing import Any

import pytest

from ogk.modules.activity.application.ingest import IngestEventBatch
from ogk.platform.clock import FakeClock
from tests.integration.activity.conftest import Device, entries, ingest, outcomes, stamp

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-053", "FR-053a", "FR-054", "FR-112"),
]

SUBJECT_AAD = "activity_events.subject"


def test_a_partial_batch_stores_the_valid_events_and_counts_every_outcome(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    now = fake_clock.now()
    items = entries(
        device.event(fake_clock),
        device.event(fake_clock, subject="C:\\x.exe"),
        device.event(fake_clock, ts=stamp(now - dt.timedelta(days=100))),
        {**device.event(fake_clock), "url": "https://example.org/a"},
        device.event(fake_clock, type="domain_query", subject="example.org"),
    )
    known = items[0]
    ingest(business_app, device, [known])
    result = ingest(business_app, device, items)
    assert outcomes(result) == [
        ("DUPLICATE", None),
        ("REJECTED", "INVALID_SUBJECT"),
        ("DISCARDED", "RETENTION_EXPIRED"),
        ("REJECTED", "PROHIBITED_FIELD"),
        ("ACCEPTED", None),
    ]
    assert (result.accepted, result.duplicate, result.discarded, result.rejected) == (1, 1, 1, 2)
    assert [r.event_id for r in result.results] == [event_id for event_id, _ in items]
    assert db.execute("SELECT count(*) FROM activity_events").fetchone()[0] == 2
    sync = dict(db.execute("SELECT event_id, outcome FROM event_sync_records").fetchall())
    assert sync == {
        str(items[0][0]): "ACCEPTED",
        str(items[2][0]): "DISCARDED",
        str(items[4][0]): "ACCEPTED",
    }
    # A discarded event is final: resent, it is DUPLICATE.
    assert outcomes(ingest(business_app, device, [items[2]])) == [("DUPLICATE", None)]


def test_late_and_out_of_order_events_keep_their_time(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    now = fake_clock.now()
    times = [now - dt.timedelta(days=d) for d in (2, 30, 1, 89)]
    ingest(business_app, device, entries(*(device.event(fake_clock, ts=stamp(t)) for t in times)))
    stored = [r[0] for r in db.execute("SELECT ts FROM activity_events ORDER BY id").fetchall()]
    assert [s[:19] for s in stored] == [t.strftime("%Y-%m-%dT%H:%M:%S") for t in times]


def test_the_subject_is_encrypted_and_indexed(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    ingest(
        business_app,
        device,
        entries(
            device.event(fake_clock, subject="game.exe"),
            device.event(fake_clock, type="app_stop", subject="game.exe", duration_sec=5),
            device.event(fake_clock, type="domain_query", subject="example.org"),
            device.event(fake_clock, type="unlock_request", subject=""),
        ),
    )
    rows = db.execute(
        "SELECT type, subject_enc, subject_index FROM activity_events ORDER BY id"
    ).fetchall()
    business = business_app.state.container.business
    cipher, indexer = business.cipher, business.indexer
    assert [cipher.decrypt_str(r[1], aad=SUBJECT_AAD) for r in rows[:3]] == [
        "game.exe",
        "game.exe",
        "example.org",
    ]
    assert rows[0][1] != rows[1][1]  # fresh nonce per value
    assert rows[0][2] == rows[1][2]  # equal subjects share an index, so reports group them
    assert rows[0][2] != rows[2][2]
    assert rows[0][2] == indexer.index("activity.subject\0game.exe")
    assert rows[0][2] != indexer.index("game.exe")  # domain-separated from other indexes
    assert rows[0][2] != indexer.email_index("game.exe")
    assert rows[3][1:] == (None, None)  # an empty subject stores nothing


def test_nothing_is_stored_or_answered_when_the_commit_fails(
    business_app: Any, device: Device, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    service: IngestEventBatch = business_app.state.container.business.activity.ingest
    real = service.ctx.events

    class Failing:
        def __init__(self, uow: Any) -> None:
            self._store = real(uow)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._store, name)

        def add(self, *args: Any, **kwargs: Any) -> None:
            self._store.add(*args, **kwargs)
            raise RuntimeError("the disk is full")  # after the inserts, before the commit

    failing = IngestEventBatch(dataclasses.replace(service.ctx, events=Failing))
    with pytest.raises(RuntimeError):
        failing.execute(device.uploader, uuid.uuid4(), entries(device.event(fake_clock)))
    assert db.execute("SELECT count(*) FROM activity_events").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM event_sync_records").fetchone()[0] == 0
