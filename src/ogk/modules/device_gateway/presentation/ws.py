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
``auth.refresh`` moves the expiry (``auth.ok``) or closes ``4401``. ``command.ack`` and
``command.result`` run commands' use cases (US6) and are answered ``command.ack.ok`` /
``command.result.ok`` (another device's or an unknown command: ``error NOT_FOUND``).
``deletion.confirm`` (US8, R-91) confirms the device's instruction and is answered
``deletion.confirm.ok {instruction_id, status}`` (Contract Pack v1.7.0; another device's or an
unknown instruction: ``error NOT_FOUND``). Unknown
types get ``error UNKNOWN_TYPE``, invalid payloads ``error INVALID_MESSAGE``; payload values are
never echoed.

Commands (US6, research R-71): right after ``hello``, the device's unacknowledged open commands
are posted in ``seq`` order, at most 6 in flight; the next ones follow each ack, result and
heartbeat (before the heartbeat's ack). A command is posted once per connection, and becomes
``DELIVERED`` when its frame was written.

Deletion instructions (US8, R-91): after the commands of each top-up, every open instruction not
yet posted on the connection is posted as ``deletion.instruction`` (while two outbox places stay
free); it becomes ``DELIVERED`` when its frame was written.

Use cases run in the thread pool; the connection, its outbox and the registry stay on the loop.
"""

from __future__ import annotations

import contextlib
import json
import logging
import uuid
from collections import deque
from collections.abc import Mapping
from typing import Any, Literal

import anyio
import anyio.to_thread
from fastapi import APIRouter, WebSocket
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from starlette.responses import JSONResponse
from starlette.websockets import WebSocketDisconnect

from ogk.modules.commands.public import delivery_payload
from ogk.modules.device_gateway.adapters import instruction_posts, written_callback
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
    write_next,
)
from ogk.platform.clock import Clock
from ogk.platform.web.timestamps import api_timestamp
from ogk.shared.domain.errors import (
    ClientAddressUnavailable,
    DomainError,
    InvalidValue,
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


class AuthRefresh(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    access_token: str


class CommandAck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command_id: uuid.UUID
    seq: int


class CommandResultMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command_id: uuid.UUID
    outcome: Literal["EXECUTED", "FAILED"]
    executed_at: AwareDatetime
    failure_code: (
        Literal["EXPIRED_ON_DEVICE", "SUPERSEDED_ON_DEVICE", "ENFORCEMENT_ERROR", "NOT_APPLICABLE"]
        | None
    ) = None


class DeletionConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruction_id: uuid.UUID
    deleted_at: AwareDatetime  # validated, never stored (R-91)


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
        await self._top_up(device, connection)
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
            try:
                await write_next(connection, self._ws.send_text)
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
        elif kind in {"command.ack", "command.result"} and device.deletion_pending:
            # Deletion-only mode (US8, R-92): its commands were deleted with the child.
            self._error(connection, "NOT_FOUND", "Unknown for this device.", reply_to)
        elif kind == "command.ack":
            await self._command_ack(device, connection, payload, reply_to)
        elif kind == "command.result":
            await self._command_result(device, connection, payload, reply_to)
        elif kind == "deletion.confirm":
            await self._deletion_confirm(device, connection, payload, reply_to)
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
        await self._top_up(device, connection)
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

    # ------------------------------------------------------------------ commands (US6)
    async def _top_up(self, device: AuthenticatedDevice, connection: Connection) -> None:
        """Post the unacknowledged commands not yet posted on this connection, within the
        window. Settled ones (acknowledged, done, expired) leave the window. A deleted child's
        device gets its deletion instructions only (US8, R-92)."""
        if device.deletion_pending:
            await self._top_up_instructions(device, connection)
            return
        commands = await anyio.to_thread.run_sync(
            self._services.open_commands.execute, device.device_id
        )
        connection.in_flight &= {c.id for c in commands}
        mark = self._services.ctx.mark_delivered
        for command in commands:
            if command.id in connection.command_ids:
                continue
            if not self._registry.post_command(
                connection,
                command.id,
                delivery_payload(command),
                written_callback(mark, device.device_id, command.id),
            ):
                break  # the window is full (or the connection is closing)
        await self._top_up_instructions(device, connection)

    async def _top_up_instructions(
        self, device: AuthenticatedDevice, connection: Connection
    ) -> None:
        """Post the open deletion instructions not yet posted on this connection (US8, R-91)."""
        instructions = self._services.ctx.instructions
        messages = await anyio.to_thread.run_sync(instructions.open, device.device_id)
        for instruction_id, payload, written in instruction_posts(
            instructions, device.device_id, messages
        ):
            text = self._registry.envelope("deletion.instruction", payload)
            if not connection.post_instruction(instruction_id, text, written=written):
                continue  # posted already, or no room: the next top-up offers it again

    async def _deletion_confirm(
        self,
        device: AuthenticatedDevice,
        connection: Connection,
        payload: dict[str, Any],
        reply_to: str,
    ) -> None:
        try:
            instruction_id = DeletionConfirm.model_validate(payload).instruction_id
        except ValidationError:
            self._error(connection, "INVALID_MESSAGE", "The message is invalid.", reply_to)
            return
        # The handshake's client address, resolved by the middleware exactly like a REST request's
        # (X-Forwarded-For only from a trusted proxy); audited with a CHILD revocation.
        source_ip = getattr(self._ws.state, "client_ip", None)
        try:
            done = await anyio.to_thread.run_sync(
                self._services.ctx.confirm_instruction, device.device_id, instruction_id, source_ip
            )
        except NotFound:
            self._error(connection, "NOT_FOUND", "Unknown for this device.", reply_to)
            return
        except ClientAddressUnavailable:  # nothing changed; the agent retries
            self._error(connection, "INTERNAL", "Try again later.", reply_to)
            return
        payload_ok = {"instruction_id": str(done.instruction_id), "status": done.status}
        text = self._registry.envelope("deletion.confirm.ok", payload_ok)
        if not done.revoked:
            connection.post(text)
            return
        # A CHILD confirmation revoked the device (US8, R-91, R-92): answer, then close 4403.
        registry, device_id = self._registry, device.device_id

        async def revoked() -> None:
            registry.terminate(device_id)

        if not connection.post(text, written=revoked):
            registry.terminate(device_id)

    async def _command_ack(
        self,
        device: AuthenticatedDevice,
        connection: Connection,
        payload: dict[str, Any],
        reply_to: str,
    ) -> None:
        try:
            command_id = CommandAck.model_validate(payload).command_id
        except ValidationError:
            self._error(connection, "INVALID_MESSAGE", "The message is invalid.", reply_to)
            return
        try:
            command = await anyio.to_thread.run_sync(
                self._services.ctx.acknowledge, device.device_id, command_id
            )
        except NotFound:
            self._error(connection, "NOT_FOUND", "Unknown for this device.", reply_to)
            return
        connection.in_flight.discard(command_id)
        self._reply(
            connection, "command.ack.ok", {"command_id": str(command.id), "status": command.status}
        )
        await self._top_up(device, connection)

    async def _command_result(
        self,
        device: AuthenticatedDevice,
        connection: Connection,
        payload: dict[str, Any],
        reply_to: str,
    ) -> None:
        try:
            result = CommandResultMessage.model_validate(payload)
        except ValidationError:
            self._error(connection, "INVALID_MESSAGE", "The message is invalid.", reply_to)
            return
        try:
            command = await anyio.to_thread.run_sync(
                self._services.ctx.report_result,
                device.device_id,
                result.command_id,
                result.outcome,
                result.failure_code,
            )
        except InvalidValue:
            self._error(connection, "INVALID_MESSAGE", "The message is invalid.", reply_to)
            return
        except NotFound:
            self._error(connection, "NOT_FOUND", "Unknown for this device.", reply_to)
            return
        connection.in_flight.discard(result.command_id)
        self._reply(
            connection,
            "command.result.ok",
            {"command_id": str(command.id), "status": command.status},
        )
        await self._top_up(device, connection)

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
