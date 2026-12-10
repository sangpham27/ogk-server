"""Helpers for the device WebSocket tests (tasks T118 - T120; websocket-protocol.md).

Tests drive the socket through ``TestClient.websocket_connect`` on the business application. The
fake clock controls token expiry and the inbound rate window; ``on_loop`` runs a callable on the
application's event loop (the ``ConnectionRegistry`` belongs to it), so no test sleeps.

``round_trip`` proves that nothing else was queued for the device: the server answers frames in
order through one outgoing queue, so the next message after a heartbeat is its ack unless
something was posted before it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.api.device.test_device_policy import Device
from tests.api.devices.conftest import Household, admin, db, enroll, home, neighbour, new_code

__all__ = ["admin", "db", "home", "neighbour"]

WS = f"{API}/device/ws"
T = TypeVar("T")


class WsDevice(Device):
    """An enrolled device that remembers its fingerprint, so it can refresh its tokens."""

    def __init__(self, body: dict[str, Any], fingerprint: str) -> None:
        super().__init__(body)
        self.fingerprint = fingerprint

    def refreshed(self, client: TestClient) -> str:
        """Rotate the token pair over REST; returns the new access token."""
        response = client.post(
            f"{API}/device/tokens/refresh",
            json={
                "device_id": self.device_id,
                "refresh_token": self.refresh_token,
                "device_fingerprint": self.fingerprint,
            },
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert response.status_code == 200, response.text
        self.access_token = response.json()["access_token"]
        self.refresh_token = response.json()["refresh_token"]
        return self.access_token


def device(client: TestClient, household: Household) -> WsDevice:
    fingerprint = f"fp-{uuid.uuid4().hex}"
    response = enroll(client, new_code(client, household), fingerprint=fingerprint)
    assert response.status_code == 201, response.text
    return WsDevice(response.json(), fingerprint)


def frame(
    kind: str, payload: dict[str, Any] | None = None, *, id_: str | None = None
) -> dict[str, Any]:
    return {
        "type": kind,
        "id": id_ or str(uuid.uuid4()),
        "ts": "2026-11-29T08:00:00.000Z",
        "payload": {} if payload is None else payload,
    }


def beat_payload(clock: FakeClock, *, applied: int = 0, used: int = 0) -> dict[str, Any]:
    local = clock.now().astimezone(dt.timezone(dt.timedelta(hours=1))).date()  # Berlin, winter
    return {
        "applied_effective_revision": applied,
        "state": "ACTIVE",
        "agent_version": "1.0.0-sim",
        "usage": {"local_date": local.isoformat(), "used_sec": used},
    }


def round_trip(ws: Any, clock: FakeClock, *, applied: int = 0) -> dict[str, Any]:
    """Send a heartbeat; the next message must be its ack. Returns the ack's payload."""
    sent = frame("heartbeat", beat_payload(clock, applied=applied))
    ws.send_json(sent)
    reply = ws.receive_json()
    assert reply["type"] == "heartbeat.ack", reply
    assert reply["payload"]["in_reply_to"] == sent["id"]
    payload: dict[str, Any] = reply["payload"]
    return payload


def registry(app: Any) -> Any:
    return app.state.container.business.gateway.registry


def on_loop(client: TestClient, fn: Callable[[], T]) -> T:
    """Run ``fn`` on the application's event loop and return its result."""
    assert client.portal is not None
    return client.portal.call(fn)


def parse_time(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
