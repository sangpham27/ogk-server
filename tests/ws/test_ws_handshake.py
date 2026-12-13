"""Device WebSocket handshake, envelope and limits (task T118; US3.16; FR-099, NFR-011;
research R-21, R-43; websocket-protocol.md §2 - §4, §6.1, §6.7, §7, §9, §10).

- The upgrade is authenticated by ``Authorization: Bearer <access token>`` only. A missing,
  invalid or expired token, a refresh token, or any query string (a token in the URL would reach
  logs) is refused with HTTP 401 and no upgrade (denial response with the error code).
- ``hello`` is the first message: device id, server time, heartbeat interval 60 s, the token's
  expiry and the latest effective revision.
- One connection per device: a second connection for the same device closes the older one with
  ``4409`` ("replaced by a newer connection"); the newer one stays open.
- Text frames of UTF-8 JSON only, at most 64 KiB: binary, oversize, non-JSON frames, or an
  envelope that is not exactly ``type``/``id``/``ts``/``payload`` close with ``4400``. An unknown
  ``type`` is answered with ``error UNKNOWN_TYPE``, an invalid payload with ``error
  INVALID_MESSAGE``; the socket stays open and payload values are never echoed.
- Inbound rate: at most 20 messages per 10 s; messages 21 - 40 in the window get ``error
  RATE_LIMITED`` and are not processed; the 41st closes with ``4429``.
- Token expiry on an open socket: ``auth.expiring`` 60 s before; ``auth.refresh`` with a new token
  of the same device moves the expiry (``auth.ok``); an invalid one closes ``4401``; without a
  refresh the socket closes ``4401`` at expiry (on the periodic check or the next frame).
- The outgoing queue holds 8 messages; a 9th closes the socket with ``1011``. Shutdown closes
  every socket with ``1001``. ``ogk serve`` sets ping 30 s, pong timeout 20 s, frames 64 KiB.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

from ogk.platform.clock import FakeClock
from ogk.platform.security.keys_cli import generate_dev_keys
from tests.api.devices.conftest import Household
from tests.api.policies.conftest import bearer
from tests.ws.conftest import (
    WS,
    beat_payload,
    frame,
    on_loop,
    parse_time,
    registry,
    round_trip,
)
from tests.ws.conftest import device as enrolled

pytestmark = [pytest.mark.ws, pytest.mark.req("FR-099", "NFR-011")]

MAX_FRAME = 64 * 1024


def refused(client: TestClient, path: str, headers: dict[str, str]) -> Any:
    with (
        pytest.raises(WebSocketDenialResponse) as denied,
        client.websocket_connect(path, headers=headers),
    ):
        pass  # pragma: no cover - the upgrade is refused
    return denied.value


def closed(ws: Any) -> int:
    with pytest.raises(WebSocketDisconnect) as gone:
        ws.receive_json()
    return int(gone.value.code)


# ----------------------------------------------------------------------------- handshake
@pytest.mark.req("FR-058")  # reused by US6 (T369)
def test_hello_follows_a_header_authenticated_upgrade(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    with bclient.websocket_connect(WS, headers=device.headers()) as ws:
        hello = ws.receive_json()
    assert set(hello) == {"type", "id", "ts", "payload"}
    assert hello["type"] == "hello"
    assert uuid.UUID(hello["id"]).version == 4
    payload = hello["payload"]
    assert set(payload) == {
        "device_id",
        "server_time",
        "heartbeat_interval_sec",
        "token_expires_at",
        "latest_effective_revision",
    }
    assert payload["device_id"] == device.device_id
    assert parse_time(payload["server_time"]) == fake_clock.now()
    assert payload["heartbeat_interval_sec"] == 60
    assert parse_time(payload["token_expires_at"]) == fake_clock.now() + dt.timedelta(minutes=15)
    assert payload["latest_effective_revision"] == 1


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("no-header", "UNAUTHENTICATED"),
        ("unknown-token", "UNAUTHENTICATED"),
        ("refresh-token", "UNAUTHENTICATED"),
        ("expired", "TOKEN_EXPIRED"),
        ("query-string-only", "UNAUTHENTICATED"),
        ("query-string-and-header", "UNAUTHENTICATED"),
    ],
)
def test_the_upgrade_is_refused_without_a_valid_header_token(
    bclient: TestClient, home: Household, fake_clock: FakeClock, case: str, expected: str
) -> None:
    device = enrolled(bclient, home)
    path, headers = WS, device.headers()
    if case == "no-header":
        headers = {}
    elif case == "unknown-token":
        headers = bearer("not-a-token")
    elif case == "refresh-token":
        headers = bearer(device.refresh_token)
    elif case == "expired":
        fake_clock.advance(minutes=15)
    elif case == "query-string-only":
        path, headers = f"{WS}?access_token={device.access_token}", {}
    else:
        path = f"{WS}?access_token={device.access_token}"
    denial = refused(bclient, path, headers)
    assert denial.status_code == 401
    assert denial.json()["error"]["code"] == expected
    assert device.access_token not in denial.text


@pytest.mark.req("FR-058")  # reused by US6 (T369)
def test_a_second_connection_replaces_the_first_with_4409(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    with bclient.websocket_connect(WS, headers=device.headers()) as first:
        assert first.receive_json()["type"] == "hello"
        with bclient.websocket_connect(WS, headers=device.headers()) as second:
            assert second.receive_json()["type"] == "hello"
            assert closed(first) == 4409
            assert round_trip(second, fake_clock)["latest_effective_revision"] == 1


def test_another_device_keeps_its_connection(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    one, two = enrolled(bclient, home), enrolled(bclient, home)
    with (
        bclient.websocket_connect(WS, headers=one.headers()) as first,
        bclient.websocket_connect(WS, headers=two.headers()) as second,
    ):
        assert first.receive_json()["type"] == "hello"
        assert second.receive_json()["type"] == "hello"
        assert round_trip(first, fake_clock)["sync_required"] is True
        assert round_trip(second, fake_clock)["sync_required"] is True


# ----------------------------------------------------------------------------- frames
def padded(size: int) -> str:
    """An envelope of exactly ``size`` bytes with an unknown type."""
    base = json.dumps(frame("x.unknown", {"pad": ""}), separators=(",", ":"))
    return base.replace('"pad":""', '"pad":"' + "a" * (size - len(base)) + '"')


@pytest.mark.parametrize(
    "bad",
    [
        "binary",
        "oversize",
        "not-json",
        "array",
        "envelope-unknown-key",
        "missing-id",
        "id-not-uuid",
        "type-not-string",
        "payload-not-object",
    ],
)
def test_protocol_violations_close_with_4400(
    bclient: TestClient, home: Household, bad: str
) -> None:
    device = enrolled(bclient, home)
    good = frame("heartbeat", {})
    with bclient.websocket_connect(WS, headers=device.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        if bad == "binary":
            ws.send_bytes(json.dumps(good).encode())
        elif bad == "oversize":
            ws.send_text(padded(MAX_FRAME + 1))
        elif bad == "not-json":
            ws.send_text("{not json")
        elif bad == "array":
            ws.send_text("[]")
        elif bad == "envelope-unknown-key":
            ws.send_json({**good, "extra": 1})
        elif bad == "missing-id":
            ws.send_json({k: v for k, v in good.items() if k != "id"})
        elif bad == "id-not-uuid":
            ws.send_json({**good, "id": "17"})
        elif bad == "type-not-string":
            ws.send_json({**good, "type": 7})
        else:
            ws.send_json({**good, "payload": []})
        assert closed(ws) == 4400


def test_a_frame_of_exactly_64_kib_is_read(bclient: TestClient, home: Household) -> None:
    device = enrolled(bclient, home)
    with bclient.websocket_connect(WS, headers=device.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        text = padded(MAX_FRAME)
        assert len(text.encode()) == MAX_FRAME
        ws.send_text(text)
        reply = ws.receive_json()
        assert (reply["type"], reply["payload"]["code"]) == ("error", "UNKNOWN_TYPE")


def test_unknown_types_and_invalid_payloads_are_errors_on_an_open_socket(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    with bclient.websocket_connect(WS, headers=device.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        unknown = frame("policy.please", {"secret": "do-not-echo-1"})
        ws.send_json(unknown)
        reply = ws.receive_json()
        assert reply["type"] == "error"
        assert set(reply["payload"]) == {"code", "message", "in_reply_to"}
        assert (reply["payload"]["code"], reply["payload"]["in_reply_to"]) == (
            "UNKNOWN_TYPE",
            unknown["id"],
        )

        extra = frame("heartbeat", {**beat_payload(fake_clock), "note": "do-not-echo-2"})
        bad_value = frame("heartbeat", {**beat_payload(fake_clock), "state": "do-not-echo-3"})
        missing = frame("heartbeat", {"state": "ACTIVE"})
        for sent in (extra, bad_value, missing):
            ws.send_json(sent)
            reply = ws.receive_json()
            assert (reply["type"], reply["payload"]["code"]) == ("error", "INVALID_MESSAGE")
            assert reply["payload"]["in_reply_to"] == sent["id"]
            assert "do-not-echo" not in json.dumps(reply)
        assert round_trip(ws, fake_clock)["sync_required"] is True


def test_the_inbound_rate_limit(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    with bclient.websocket_connect(WS, headers=device.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        for _ in range(20):
            ws.send_json(frame("x.unknown"))
            assert ws.receive_json()["payload"]["code"] == "UNKNOWN_TYPE"
        fake_clock.advance(seconds=10)  # a new window
        for _ in range(20):
            ws.send_json(frame("x.unknown"))
            assert ws.receive_json()["payload"]["code"] == "UNKNOWN_TYPE"
        for _ in range(20):
            limited = frame("heartbeat", beat_payload(fake_clock))
            ws.send_json(limited)
            reply = ws.receive_json()
            assert (reply["type"], reply["payload"]["code"]) == ("error", "RATE_LIMITED")
            assert reply["payload"]["in_reply_to"] == limited["id"]
        ws.send_json(frame("x.unknown"))
        assert closed(ws) == 4429


# ----------------------------------------------------------------------------- token expiry
def test_auth_expiring_then_auth_refresh_moves_the_expiry(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    issued = fake_clock.now()
    gateway = registry(business_app)
    with bclient.websocket_connect(WS, headers=device.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        fake_clock.advance(minutes=13, seconds=59)
        on_loop(bclient, gateway.sweep)
        round_trip(ws, fake_clock)  # nothing earlier than 60 s before expiry

        fake_clock.advance(seconds=1)
        on_loop(bclient, gateway.sweep)
        expiring = ws.receive_json()
        assert expiring["type"] == "auth.expiring"
        assert parse_time(expiring["payload"]["token_expires_at"]) == issued + dt.timedelta(
            minutes=15
        )
        on_loop(bclient, gateway.sweep)
        round_trip(ws, fake_clock)  # sent once

        sent = frame("auth.refresh", {"access_token": device.refreshed(bclient)})
        ws.send_json(sent)
        ok = ws.receive_json()
        assert ok["type"] == "auth.ok"
        assert ok["payload"]["in_reply_to"] == sent["id"]
        renewed = parse_time(ok["payload"]["token_expires_at"])
        assert renewed == fake_clock.now() + dt.timedelta(minutes=15)

        fake_clock.advance(minutes=2)  # past the first token's expiry
        on_loop(bclient, gateway.sweep)
        round_trip(ws, fake_clock)

        fake_clock.set(renewed - dt.timedelta(seconds=60))
        on_loop(bclient, gateway.sweep)
        assert ws.receive_json()["type"] == "auth.expiring"  # again, for the new token
        fake_clock.set(renewed)
        on_loop(bclient, gateway.sweep)
        assert closed(ws) == 4401


def test_an_expired_token_closes_4401_on_the_next_frame(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    device = enrolled(bclient, home)
    with bclient.websocket_connect(WS, headers=device.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        fake_clock.advance(minutes=15)
        ws.send_json(frame("heartbeat", beat_payload(fake_clock)))
        assert closed(ws) == 4401


@pytest.mark.parametrize("case", ["garbage", "other-device", "refresh-token"])
def test_an_invalid_auth_refresh_closes_4401(
    bclient: TestClient, home: Household, case: str
) -> None:
    device, other = enrolled(bclient, home), enrolled(bclient, home)
    token = {
        "garbage": "not-a-token",
        "other-device": other.access_token,
        "refresh-token": device.refresh_token,
    }[case]
    with bclient.websocket_connect(WS, headers=device.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        ws.send_json(frame("auth.refresh", {"access_token": token}))
        assert closed(ws) == 4401


# ----------------------------------------------------------------------------- outgoing queue
@pytest.mark.req("FR-058")  # reused by US6 (T369)
def test_eight_queued_messages_are_delivered_and_a_ninth_closes_1011(
    business_app: Any, bclient: TestClient, home: Household
) -> None:
    device = enrolled(bclient, home)
    notifier = business_app.state.container.business.policies.ctx.notifier
    device_id = uuid.UUID(device.device_id)
    with bclient.websocket_connect(WS, headers=device.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        on_loop(bclient, lambda: [notifier.policy_updated(device_id, 10 + i) for i in range(8)])
        received = [ws.receive_json()["payload"]["effective_revision"] for _ in range(8)]
        assert received == list(range(10, 18))
        on_loop(bclient, lambda: [notifier.policy_updated(device_id, 20 + i) for i in range(9)])
        assert closed(ws) == 1011


def test_shutdown_closes_every_socket_with_1001(
    business_app: Any, bclient: TestClient, home: Household
) -> None:
    one, two = enrolled(bclient, home), enrolled(bclient, home)
    gateway = registry(business_app)
    with (
        bclient.websocket_connect(WS, headers=one.headers()) as first,
        bclient.websocket_connect(WS, headers=two.headers()) as second,
    ):
        assert first.receive_json()["type"] == "hello"
        assert second.receive_json()["type"] == "hello"
        assert bclient.portal is not None
        bclient.portal.call(gateway.shutdown)
        assert (closed(first), closed(second)) == (1001, 1001)


# ----------------------------------------------------------------------------- ogk serve
def test_ogk_serve_sets_the_websocket_ping_pong_and_frame_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ogk.cli import main  # noqa: PLC0415

    monkeypatch.chdir(tmp_path)  # never read the developer's .env
    for name, value in generate_dev_keys().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("OGK_ENV", "development")
    monkeypatch.setenv("OGK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OGK_CONSENT_TEXT_VERSION", "v1")
    configs: list[uvicorn.Config] = []
    monkeypatch.setattr(
        uvicorn.Server, "run", lambda self, sockets=None: configs.append(self.config)
    )
    assert main(["serve"]) == 0
    (config,) = configs
    assert (config.ws_ping_interval, config.ws_ping_timeout) == (30.0, 20.0)
    assert config.ws_max_size == MAX_FRAME
