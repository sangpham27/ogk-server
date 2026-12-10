"""Publish against revoke: revoke wins (task T320; US3.15, edge case "Concurrent publish and
revoke"; FR-098, SC-019; research R-46; websocket-protocol.md §9).

A gate in the commit dispatcher holds one transaction's ``on_commit`` hooks after its commit
until the other transaction has committed and run its own hooks, so both commit orders are forced
without sleeping:

- **revoke first**: the publish reads the device as REVOKED in its own transaction: no bump, no
  notification, the device is not among ``affected_devices``. Even while the revoke's close hook
  is still held, nothing is posted; then the socket closes ``4403``.
- **publish first**: the publish raised the device while it was ACTIVE. Its ``policy.updated``
  hook is held; the revoke commits and closes the socket with ``4403``; released afterwards, the
  push is dropped. 0 ``policy.updated`` reach the device after the revocation committed.
- **publish, then revoke** (no gate): the notification sent while ACTIVE arrives, then ``4403``.

Each case ends with a fetch refused 403 ``DEVICE_REVOKED``.
"""

from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Callable, Sequence
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ogk.platform.db.uow import CommitDispatcher
from tests.api.device.test_device_policy import fetch
from tests.api.devices.conftest import Household, admin, db, home, revoke
from tests.api.policies.conftest import content, publish
from tests.ws.conftest import WS, device, on_loop, registry

__all__ = ["admin", "db", "home"]

pytestmark = [pytest.mark.concurrency, pytest.mark.req("FR-098", "SC-019")]

WAIT = 10.0  # seconds; an upper bound for event waits, never a sleep


class Gate:
    """Holds the next dispatch of ``on_commit`` hooks (after its commit) until released."""

    def __init__(self, inner: CommitDispatcher) -> None:
        self._inner = inner
        self._lock = threading.Lock()
        self._armed = False
        self.held = threading.Event()
        self.release = threading.Event()

    def arm(self) -> None:
        with self._lock:
            self._armed = True

    def dispatch(self, callbacks: Sequence[Callable[[], None]]) -> None:
        with self._lock:
            hold, self._armed = self._armed, False
        if hold:
            self.held.set()
            assert self.release.wait(WAIT)
        self._inner.dispatch(callbacks)


@pytest.fixture
def gate(business_app: Any, monkeypatch: pytest.MonkeyPatch) -> Gate:
    factory = business_app.state.container.uow
    gate = Gate(factory.dispatcher)
    monkeypatch.setattr(factory, "dispatcher", gate)
    return gate


def in_thread(fn: Callable[[], Any]) -> tuple[threading.Thread, list[Any]]:
    out: list[Any] = []
    worker = threading.Thread(target=lambda: out.append(fn()))
    worker.start()
    return worker, out


def revision(db: sqlite3.Connection, device_id: str) -> int:
    row = db.execute(
        "SELECT effective_revision FROM device_policy_state WHERE device_id = ?", (device_id,)
    ).fetchone()
    return 1 if row is None else int(row[0])  # no row until the first fetch or raise: revision 1


def close_code(ws: Any) -> int:
    with pytest.raises(WebSocketDisconnect) as gone:
        ws.receive_json()
    return int(gone.value.code)


def test_revoke_commits_first(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    gate: Gate,
) -> None:
    agent = device(bclient, home)
    gateway = registry(business_app)
    with bclient.websocket_connect(WS, headers=agent.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        gate.arm()
        worker, revoked = in_thread(lambda: revoke(bclient, home, agent.device_id))
        assert gate.held.wait(WAIT)  # the revoke committed; its close hook is held

        published = publish(bclient, home, 1, content(weekday_quota_min=45))
        assert published.status_code == 201, published.text
        assert agent.device_id not in {d["device_id"] for d in published.json()["affected_devices"]}
        assert revision(db, agent.device_id) == 1  # no bump
        assert on_loop(bclient, lambda: gateway.posted(uuid.UUID(agent.device_id))) == 0

        gate.release.set()
        worker.join(WAIT)
        assert revoked[0].status_code == 200
        assert close_code(ws) == 4403
    assert fetch(bclient, agent).status_code == 403


def test_publish_commits_first_and_its_push_is_dropped_after_the_revoke(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    gate: Gate,
) -> None:
    agent = device(bclient, home)
    gateway = registry(business_app)
    with bclient.websocket_connect(WS, headers=agent.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        gate.arm()
        worker, published = in_thread(
            lambda: publish(bclient, home, 1, content(weekday_quota_min=45))
        )
        assert gate.held.wait(WAIT)  # the publish committed; its policy.updated hook is held
        assert revision(db, agent.device_id) == 2

        assert revoke(bclient, home, agent.device_id).status_code == 200
        assert close_code(ws) == 4403

        gate.release.set()
        worker.join(WAIT)
        assert published[0].status_code == 201
        raised = {d["device_id"] for d in published[0].json()["affected_devices"]}
        assert agent.device_id in raised  # raised while ACTIVE
        assert on_loop(bclient, lambda: gateway.posted(uuid.UUID(agent.device_id))) == 0
    assert fetch(bclient, agent).status_code == 403


def test_a_push_sent_while_active_arrives_before_the_4403(
    bclient: TestClient, home: Household
) -> None:
    agent = device(bclient, home)
    with bclient.websocket_connect(WS, headers=agent.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert publish(bclient, home, 1, content(weekday_quota_min=45)).status_code == 201
        pushed = ws.receive_json()
        assert (pushed["type"], pushed["payload"]) == ("policy.updated", {"effective_revision": 2})
        assert revoke(bclient, home, agent.device_id).status_code == 200
        assert close_code(ws) == 4403
    assert fetch(bclient, agent).status_code == 403
