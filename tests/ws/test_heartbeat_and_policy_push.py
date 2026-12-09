"""WebSocket heartbeats and the ``policy.updated`` push (task T120; US3.13, US3.14; FR-093,
FR-098, NFR-011; research R-06, R-21, R-46; websocket-protocol.md §5.1, §6.2, §6.3, §10).

- ``heartbeat`` runs the same use case as ``POST /device/heartbeats`` (status and usage stored)
  and is answered with ``heartbeat.ack``: ``in_reply_to``, ``server_time``, ``sync_required``,
  ``latest_effective_revision`` and ``online_threshold_sec`` 180.
- ``policy.updated`` carries only ``effective_revision``. It is posted from the publish's
  ``on_commit`` hook, only to the ACTIVE devices whose revision the publish raised: a child
  publish reaches the child's devices without an override, an override publish its own device,
  and nothing reaches other children or households. Never before the commit (while the
  transaction is open nothing is posted) and never after a rollback.
- Posting from request threads and from plain worker threads reaches the event loop without loss
  or delay (event waits, no sleeps).
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.policies.infrastructure.repositories import SqlPolicyRepository
from ogk.platform.clock import FakeClock
from tests.api.device.test_device_policy import fetch
from tests.api.devices.conftest import Household
from tests.api.policies.conftest import content, publish, publish_override
from tests.ws.conftest import (
    WS,
    beat_payload,
    device,
    frame,
    on_loop,
    parse_time,
    registry,
    round_trip,
)

pytestmark = [pytest.mark.ws, pytest.mark.req("FR-093", "FR-098", "NFR-011")]

WAIT = 10.0  # seconds; an upper bound for event waits, never a sleep


def revision(db: sqlite3.Connection, device_id: str) -> int:
    row = db.execute(
        "SELECT effective_revision FROM device_policy_state WHERE device_id = ?", (device_id,)
    ).fetchone()
    return 1 if row is None else int(row[0])  # no row until the first fetch or raise: revision 1


# ----------------------------------------------------------------------------- heartbeat
def test_a_heartbeat_is_acknowledged_and_stored_like_the_rest_one(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent = device(bclient, home)
    with bclient.websocket_connect(WS, headers=agent.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        sent = frame("heartbeat", {**beat_payload(fake_clock, used=600), "state": "IDLE"})
        ws.send_json(sent)
        ack = ws.receive_json()
        assert ack["type"] == "heartbeat.ack"
        assert set(ack["payload"]) == {
            "in_reply_to",
            "server_time",
            "sync_required",
            "latest_effective_revision",
            "online_threshold_sec",
        }
        assert ack["payload"]["in_reply_to"] == sent["id"]
        assert parse_time(ack["payload"]["server_time"]) == fake_clock.now()
        assert ack["payload"]["sync_required"] is True
        assert ack["payload"]["latest_effective_revision"] == 1
        assert ack["payload"]["online_threshold_sec"] == 180

        assert fetch(bclient, agent).status_code == 200
        assert round_trip(ws, fake_clock, applied=1)["sync_required"] is False

    state = db.execute(
        "SELECT reported_state, applied_effective_revision FROM device_status WHERE device_id = ?",
        (agent.device_id,),
    ).fetchone()
    assert tuple(state) == ("ACTIVE", 1)
    used = db.execute(
        "SELECT used_sec FROM device_daily_usage WHERE device_id = ?", (agent.device_id,)
    ).fetchone()
    assert int(used[0]) == 600


# ----------------------------------------------------------------------------- push
def test_a_publish_pushes_only_the_new_revision_to_the_raised_devices(
    bclient: TestClient, home: Household, neighbour: Household, fake_clock: FakeClock
) -> None:
    one, two, elsewhere = device(bclient, home), device(bclient, home), device(bclient, neighbour)
    with (
        bclient.websocket_connect(WS, headers=one.headers()) as first,
        bclient.websocket_connect(WS, headers=two.headers()) as second,
        bclient.websocket_connect(WS, headers=elsewhere.headers()) as other,
    ):
        for ws in (first, second, other):
            assert ws.receive_json()["type"] == "hello"

        published = publish(bclient, home, 1, content(weekday_quota_min=90))
        assert published.status_code == 201, published.text
        raised = {
            d["device_id"]: d["effective_revision"] for d in published.json()["affected_devices"]
        }
        for ws, agent in ((first, one), (second, two)):
            pushed = ws.receive_json()
            assert pushed["type"] == "policy.updated"
            assert pushed["payload"] == {"effective_revision": raised[agent.device_id]}
        assert round_trip(other, fake_clock)["latest_effective_revision"] == 1

        override = publish_override(bclient, home, one.device_id, 0, content(weekday_quota_min=30))
        assert override.status_code == 201, override.text
        assert first.receive_json()["payload"] == {"effective_revision": raised[one.device_id] + 1}
        assert round_trip(second, fake_clock)["latest_effective_revision"] == raised[two.device_id]

        # Governed by its override, the first device is not raised by the next child publish.
        assert publish(bclient, home, 2, content(weekday_quota_min=60)).status_code == 201
        assert second.receive_json()["payload"] == {"effective_revision": raised[two.device_id] + 1}
        assert (
            round_trip(first, fake_clock)["latest_effective_revision"] == raised[one.device_id] + 1
        )


def test_nothing_is_posted_before_the_commit(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = device(bclient, home)
    gateway = registry(business_app)
    inside, release = threading.Event(), threading.Event()
    original = SqlPolicyRepository.version

    def held(self: SqlPolicyRepository, policy_id: uuid.UUID, number: int) -> Any:
        if number == 2:  # the publish's last read, after the bump and its on_commit hook
            inside.set()
            assert release.wait(WAIT)
        return original(self, policy_id, number)

    monkeypatch.setattr(SqlPolicyRepository, "version", held)
    results: list[Any] = []
    with bclient.websocket_connect(WS, headers=agent.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        worker = threading.Thread(
            target=lambda: results.append(publish(bclient, home, 1, content(weekday_quota_min=90)))
        )
        worker.start()
        assert inside.wait(WAIT)
        # The transaction is open: the revision is not committed and nothing was posted.
        assert revision(db, agent.device_id) == 1
        assert on_loop(bclient, lambda: gateway.posted(uuid.UUID(agent.device_id))) == 0
        release.set()
        worker.join(WAIT)
        assert results[0].status_code == 201
        pushed = ws.receive_json()
        assert (pushed["type"], pushed["payload"]) == ("policy.updated", {"effective_revision": 2})


def test_nothing_is_posted_after_a_rollback(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = device(bclient, home)
    original = SqlPolicyRepository.version

    def failing(self: SqlPolicyRepository, policy_id: uuid.UUID, number: int) -> Any:
        if number == 2:
            raise RuntimeError("injected failure after the bump")
        return original(self, policy_id, number)

    monkeypatch.setattr(SqlPolicyRepository, "version", failing)
    with bclient.websocket_connect(WS, headers=agent.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        with pytest.raises(RuntimeError, match="injected"):
            publish(bclient, home, 1, content(weekday_quota_min=90))
        assert revision(db, agent.device_id) == 1
        assert round_trip(ws, fake_clock)["latest_effective_revision"] == 1


# ----------------------------------------------------------------------------- threads
def test_posts_from_worker_threads_reach_the_socket_without_loss(
    business_app: Any, bclient: TestClient, home: Household
) -> None:
    agent = device(bclient, home)
    notifier = business_app.state.container.business.policies.ctx.notifier
    device_id = uuid.UUID(agent.device_id)
    threads = 8  # the outgoing queue holds 8
    start = threading.Barrier(threads)
    received: list[int] = []
    all_received = threading.Event()

    def post(n: int) -> None:
        start.wait(WAIT)
        notifier.policy_updated(device_id, 100 + n)  # a plain thread, not the loop or a worker

    with bclient.websocket_connect(WS, headers=agent.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"

        def read() -> None:
            for _ in range(threads):
                received.append(ws.receive_json()["payload"]["effective_revision"])
            all_received.set()

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        posters = [threading.Thread(target=post, args=(n,)) for n in range(threads)]
        for t in posters:
            t.start()
        for t in posters:
            t.join(WAIT)
        assert all_received.wait(WAIT), f"received only {sorted(received)}"
    assert sorted(received) == [100 + n for n in range(threads)]
