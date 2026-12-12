"""Each ``event_id`` is stored once per device, whatever the replay order (task T362; FR-052,
SC-024; research R-59 step 5).

Hypothesis draws a pool of events (valid, older than the retention floor, or invalid in one of
several ways), then uploads drawn from the pool: any subset, in any order, re-batched and
replayed. A model predicts every outcome:

- a valid event is ACCEPTED the first time and DUPLICATE on every later upload;
- an expired one is DISCARDED the first time and DUPLICATE later (it is recorded);
- an invalid one is REJECTED every time and never recorded, so it never becomes DUPLICATE.

At the end each valid or expired ``event_id`` has exactly one sync record and each valid one
exactly one stored event. Event ids are made fresh for every example, so examples that
Hypothesis replays or shrinks never see each other's records.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ogk.platform.clock import FakeClock
from tests.api.devices.conftest import Household
from tests.integration.activity.conftest import Device, ingest, new_device, outcomes, stamp

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-052", "SC-024")]

KINDS = ("valid", "valid_domain", "expired", "bad_subject", "prohibited", "bad_type", "foreign")
EXPECTED_FIRST = {
    "valid": "ACCEPTED",
    "valid_domain": "ACCEPTED",
    "expired": "DISCARDED",
}


def body(device: Device, clock: FakeClock, kind: str, n: int) -> dict[str, Any]:
    now = clock.now()
    makers = {
        "valid": lambda: device.event(
            clock, subject=f"app{n}.exe", ts=stamp(now - dt.timedelta(hours=n))
        ),
        "valid_domain": lambda: device.event(clock, type="domain_query", subject=f"site{n}.org"),
        "expired": lambda: device.event(clock, ts=stamp(now - dt.timedelta(days=91 + n))),
        "bad_subject": lambda: device.event(clock, subject=f"App{n}.EXE"),
        "prohibited": lambda: {**device.event(clock), "window_title": f"title {n}"},
        "bad_type": lambda: device.event(clock, type="keystroke"),
        "foreign": lambda: device.event(clock, device_id=str(uuid.uuid4())),  # DEVICE_MISMATCH
    }
    made: dict[str, Any] = makers[kind]()
    return made


@pytest.fixture
def device(bclient: TestClient, home: Household) -> Device:
    return new_device(bclient, home)


@settings(
    max_examples=60,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(pool=st.lists(st.sampled_from(KINDS), min_size=1, max_size=20), data=st.data())
def test_every_event_id_is_stored_once_whatever_the_replay_order(
    business_app: Any,
    device: Device,
    *,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    pool: list[str],
    data: st.DataObject,
) -> None:
    ids = [uuid.uuid4() for _ in pool]
    bodies = [body(device, fake_clock, kind, n) for n, kind in enumerate(pool)]
    indexes = st.lists(st.integers(0, len(pool) - 1), min_size=1, max_size=len(pool), unique=True)
    uploads = data.draw(st.lists(indexes, min_size=1, max_size=8), label="uploads")
    recorded: set[int] = set()
    for upload in uploads:
        result = ingest(business_app, device, [(ids[i], bodies[i]) for i in upload])
        expected = []
        for i in upload:
            kind = pool[i]
            if kind not in EXPECTED_FIRST:
                expected.append("REJECTED")
            elif i in recorded:
                expected.append("DUPLICATE")
            else:
                expected.append(EXPECTED_FIRST[kind])
                recorded.add(i)
        assert [outcome for outcome, _ in outcomes(result)] == expected, (pool, uploads)
        assert [r.event_id for r in result.results] == [ids[i] for i in upload]

    marks = ",".join("?" * len(ids))
    query = f"SELECT event_id, count(*), max(activity_event_id) FROM event_sync_records WHERE event_id IN ({marks}) GROUP BY event_id"  # noqa: E501, S608
    sync = {row[0]: row for row in db.execute(query, [str(i) for i in ids])}
    assert set(sync) == {str(ids[i]) for i in recorded}
    for i in recorded:
        _, count, event_row = sync[str(ids[i])]
        assert count == 1
        assert (event_row is not None) == (pool[i] in ("valid", "valid_domain"))
    stored = [sync[str(ids[i])][2] for i in recorded if pool[i] != "expired"]
    assert len(stored) == len(set(stored))  # one stored event per accepted event_id
