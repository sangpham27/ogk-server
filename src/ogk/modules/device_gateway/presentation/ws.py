"""The device WebSocket ``/api/v1/device/ws`` (tasks T122, T123; US3.13 - US3.16; FR-093, FR-098,
FR-099, NFR-011; research R-06, R-21, R-43; websocket-protocol.md).

Handshake (§3): the access token comes from ``Authorization: Bearer`` only. Any query string is
refused (a token in the URL would reach logs), and so is a missing, invalid or expired token or a
device that is not ACTIVE: HTTP 401 with the error body and no upgrade. Then the connection is
registered (an older one for the device closes with ``4409``) and ``hello`` is sent first.

Frames (§2, §4): UTF-8 JSON text of at most 64 KiB with exactly ``type``, ``id`` (UUIDv4),
``ts`` and an object ``payload``; anything else closes with ``4400``. Per connection at most 20
messages per 10 s: messages 21 - 40 in the window are answered ``error RATE_LIMITED`` and not
processed, the 41st closes with ``4429``. An expired access token closes with ``4401`` before the
frame is read (the registry's sweep also closes idle sockets at expiry).

Messages: ``heartbeat`` runs the REST heartbeat's use case and is answered ``heartbeat.ack``;
``auth.refresh`` moves the expiry (``auth.ok``) or closes ``4401``. ``command.ack``,
``command.result`` and ``deletion.confirm`` answer ``error NOT_FOUND`` until User Stories 6 and 8
create commands and instructions. Unknown types get ``error UNKNOWN_TYPE``, invalid payloads
``error INVALID_MESSAGE``; payload values are never echoed.

Use cases run in the thread pool; the connection, its outbox and the registry stay on the loop.
"""

from __future__ import annotations

import contextlib
import json
import logging
import uuid
from collections import deque
from collections.abc import Mapping
from typing import Any

import anyio
import anyio.to_thread
from fastapi import APIRouter, WebSocket
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.responses import JSONResponse
from starlette.websockets import WebSocketDisconnect

from ogk.modules.device_gateway.application.context import AuthenticatedDevice
from ogk.modules.device_gateway.application.heartbeat import HeartbeatDevice
from ogk.modules.device_gateway.application.services import GatewayServices
from ogk.modules.device_gateway.presentation.rest_fallback import Heartbeat, heartbeat_state
from ogk.modules.device_gateway.registry import (
    CLOSE_PROTOCOL,
    CLOSE_RATE_LIMITED,
    CLOSE_REVOKED,
    CLOSE_SERVER_ERROR,
    CLOSE_SHUTDOWN,
    CLOSE_UNAUTHORIZED,
    Connection,
    ConnectionRegistry,
)
from ogk.platform.clock import Clock
from ogk.platform.web.timestamps import api_timestamp
from ogk.shared.domain.errors import (
    DomainError,
    NotFound,
    PermissionDenied,
    Unauthenticated,
    ValidationFailed,
)

log = logging.getLogger("ogk.device_gateway")

MAX_FRAME_BYTES = 64 * 1024
HEARTBEAT_INTERVAL_SEC = 60
ONLINE_THRESHOLD_SEC = 180  # FR-046
RATE_WINDOW_SEC = 10.0
RATE_ALLOWED = 20
RATE_CLOSE_AFTER = 40
ENVELOPE_KEYS = frozenset({"type", "id", "ts", "payload"})
NOT_YET = frozenset({"command.ack", "command.result", "deletion.confirm"})  # US6, US8


class AuthRefresh(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    access_token: str


class _Violation(Exception):
    """A frame that breaks the protocol: close with 4400."""


class _RateWindow:
    """Arrival times of the last 10 s (fake-clock friendly: the application's clock)."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._times: deque[float] = deque()

    def count(self) -> int:
        now = self._clock.now().timestamp()
        while self._times and self._times[0] <= now - RATE_WINDOW_SEC:
            self._times.popleft()
        self._times.append(now)
        return len(self._times)


def _envelope(text: str) -> dict[str, Any]:
    try:
        message = json.loads(text)
    except ValueError:
        raise _Violation() from None
    if not isinstance(message, dict) or set(message) != ENVELOPE_KEYS:
        raise _Violation()
    if not isinstance(message["type"], str) or not isinstance(message["ts"], str):
        raise _Violation()
    if not isinstance(message["payload"], dict) or not isinstance(message["id"], str):
        raise _Violation()
    try:
        if uuid.UUID(message["id"]).version != 4:  # noqa: PLR2004 - UUIDv4 (§4)
            raise _Violation()
    except ValueError:
        raise _Violation() from None
    return message


def _bearer(websocket: WebSocket) -> str | None:
    scheme, _, token = websocket.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        return None
    return token.strip() or None


class DeviceSocket:
    def __init__(self, services: GatewayServices, websocket: WebSocket) -> None:
        self._services = services
        self._registry: ConnectionRegistry = services.registry
        self._clock = services.ctx.clock
        self._ws = websocket
        self._rate = _RateWindow(self._clock)

    # ------------------------------------------------------------------ handshake
    async def run(self) -> None:
        device = await self._authenticate()
        if device is None:
            return
        await self._ws.accept()
        connection = Connection(device.device_id, device.expires_at)
        if not self._registry.register(connection):  # revoked meanwhile, or shutting down
            revoked = self._registry.is_revoked(device.device_id)
            await self._ws.close(CLOSE_REVOKED if revoked else CLOSE_SHUTDOWN)
            return
        try:
            await self._serve(device, connection)
        finally:
            self._registry.unregister(connection)
        if connection.close_code is not None:
            with contextlib.suppress(RuntimeError, WebSocketDisconnect, OSError):
                await self._ws.close(connection.close_code)  # unless the client went first

    async def _authenticate(self) -> AuthenticatedDevice | None:
        token = _bearer(self._ws)
        if self._ws.url.query or token is None:
            await self._deny(Unauthenticated())
            return None
        try:
            device = await anyio.to_thread.run_sync(
                self._services.authenticate_socket.execute, token
            )
        except (Unauthenticated, PermissionDenied) as exc:
            await self._deny(exc)
            return None
        if self._registry.is_revoked(device.device_id):
            await self._deny(PermissionDenied(code="DEVICE_REVOKED"))
            return None
        return device

    async def _deny(self, error: DomainError) -> None:
        """HTTP 401 and no upgrade (§3), with the error body; the token is never echoed."""
        state = self._ws.scope.get("state", {})
        body = {
            "error": {
                "code": error.code,
                "message": error.message,
                "request_id": state.get("request_id", str(uuid.uuid4())),
            }
        }
        try:
            await self._ws.send_denial_response(JSONResponse(body, status_code=401))
        except RuntimeError:  # the server has no denial-response extension
            await self._ws.close(CLOSE_UNAUTHORIZED)

    async def _serve(self, device: AuthenticatedDevice, connection: Connection) -> None:
        try:
            latest = await anyio.to_thread.run_sync(self._services.latest_revision.execute, device)
        except PermissionDenied:
            connection.close(CLOSE_REVOKED)
            return
        if connection.closing.is_set():
            return
        await self._ws.send_text(
            self._registry.envelope(
                "hello",
                {
                    "device_id": str(device.device_id),
                    "server_time": api_timestamp(self._clock.now()),
                    "heartbeat_interval_sec": HEARTBEAT_INTERVAL_SEC,
                    "token_expires_at": api_timestamp(connection.token_expires_at),
                    "latest_effective_revision": latest,
                },
            )
        )
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(self._write, connection)
            tasks.start_soon(self._read, device, connection)
            await connection.closing.wait()
            tasks.cancel_scope.cancel()

    # ------------------------------------------------------------------ outgoing
    async def _write(self, connection: Connection) -> None:
        while True:
            await connection.has_mail.wait()
            if connection.closing.is_set():
                return
            text = connection.take()
            if text is None:
                continue
            try:
                await self._ws.send_text(text)
            except (RuntimeError, WebSocketDisconnect, OSError):
                connection.close(None)
                return

    def _reply(self, connection: Connection, kind: str, payload: dict[str, Any]) -> None:
        connection.post(self._registry.envelope(kind, payload))

    def _error(self, connection: Connection, code: str, message: str, in_reply_to: str) -> None:
        self._reply(
            connection, "error", {"code": code, "message": message, "in_reply_to": in_reply_to}
        )

    # ------------------------------------------------------------------ incoming
    async def _read(self, device: AuthenticatedDevice, connection: Connection) -> None:
        while not connection.closing.is_set():
            try:
                received = await self._ws.receive()
            except (RuntimeError, WebSocketDisconnect, OSError):
                connection.close(None)
                return
            if received["type"] == "websocket.disconnect":
                connection.close(None)
                return
            if connection.revoked or connection.closing.is_set():
                return  # frames on a revoked connection are dropped
            try:
                await self._handle(device, connection, received)
            except _Violation:
                connection.close(CLOSE_PROTOCOL)
            except Exception:  # an unexpected failure ends this socket, not the server
                log.exception("websocket message failed", extra={"event": "ws_message_failed"})
                connection.close(CLOSE_SERVER_ERROR)

    async def _handle(
        self, device: AuthenticatedDevice, connection: Connection, received: Mapping[str, Any]
    ) -> None:
        text = received.get("text")
        if text is None or len(text.encode("utf-8")) > MAX_FRAME_BYTES:
            raise _Violation()  # binary or oversize
        if self._clock.now() >= connection.token_expires_at:
            connection.close(CLOSE_UNAUTHORIZED)
            return
        message = _envelope(text)
        seen = self._rate.count()
        if seen > RATE_CLOSE_AFTER:
            connection.close(CLOSE_RATE_LIMITED)
            return
        if seen > RATE_ALLOWED:
            self._error(connection, "RATE_LIMITED", "Too many messages.", message["id"])
            return
        kind, payload, reply_to = message["type"], message["payload"], message["id"]
        if kind == "heartbeat":
            await self._heartbeat(device, connection, payload, reply_to)
        elif kind == "auth.refresh":
            await self._refresh(device, connection, payload, reply_to)
        elif kind in NOT_YET:
            self._error(connection, "NOT_FOUND", "Unknown for this device.", reply_to)
        else:
            self._error(connection, "UNKNOWN_TYPE", "Unknown message type.", reply_to)

    async def _heartbeat(
        self,
        device: AuthenticatedDevice,
        connection: Connection,
        payload: dict[str, Any],
        reply_to: str,
    ) -> None:
        try:
            state = heartbeat_state(Heartbeat.model_validate(payload))
        except ValidationError:
            self._error(connection, "INVALID_MESSAGE", "The heartbeat is invalid.", reply_to)
            return
        sender = HeartbeatDevice(
            device_id=device.device_id, child_id=device.child_id, parent_id=device.parent_id
        )
        try:
            outcome = await anyio.to_thread.run_sync(
                self._services.heartbeat.execute, sender, state
            )
        except ValidationFailed:
            self._error(connection, "INVALID_MESSAGE", "The heartbeat is invalid.", reply_to)
            return
        except (PermissionDenied, NotFound):
            connection.close(CLOSE_REVOKED)
            return
        self._reply(
            connection,
            "heartbeat.ack",
            {
                "in_reply_to": reply_to,
                "server_time": api_timestamp(outcome.server_time),
                "sync_required": outcome.sync_required,
                "latest_effective_revision": outcome.latest_effective_revision,
                "online_threshold_sec": ONLINE_THRESHOLD_SEC,
            },
        )

    async def _refresh(
        self,
        device: AuthenticatedDevice,
        connection: Connection,
        payload: dict[str, Any],
        reply_to: str,
    ) -> None:
        try:
            token = AuthRefresh.model_validate(payload).access_token
        except ValidationError:
            self._error(connection, "INVALID_MESSAGE", "The message is invalid.", reply_to)
            return
        try:
            expires_at = await anyio.to_thread.run_sync(
                self._services.refresh_socket.execute, device.device_id, token
            )
        except Unauthenticated:
            connection.close(CLOSE_UNAUTHORIZED)
            return
        self._registry.extend(connection, expires_at)
        self._reply(
            connection,
            "auth.ok",
            {"in_reply_to": reply_to, "token_expires_at": api_timestamp(expires_at)},
        )


def build_device_ws_router(services: GatewayServices) -> APIRouter:
    router = APIRouter()

    @router.websocket("/device/ws")
    async def device_ws(websocket: WebSocket) -> None:
        await DeviceSocket(services, websocket).run()

    return router
