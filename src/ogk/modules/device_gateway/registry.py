"""``ConnectionRegistry``: the open device WebSockets (task T121; research R-06, R-21, R-43;
websocket-protocol.md §2, §7, §9, §10).

- **Owned by the event loop.** Connections, their outboxes and the revoked set are touched only
  on the loop thread. The two entry points other threads use, ``terminate`` and ``notify``, hop
  onto the loop with ``call_soon_threadsafe`` (posting from a request worker that is already on
  the loop through the commit dispatcher runs inline). A post is never dropped for being made from
  another thread, and it wakes the loop at once.
- **One connection per device.** Registering a second connection closes the older one with
  ``4409`` ("replaced by a newer connection"); the newer one stays.
- **Revocation.** ``terminate`` marks the device revoked, closes its socket with ``4403`` and
  discards what was queued; every later post to that device is dropped and a registration for it
  is refused, so nothing reaches a revoked device after its revocation committed, whatever order
  the hooks of concurrent transactions run in (R-46). The mark is kept only while an access token
  issued before the revocation could still be valid: the access lifetime (15 min) plus 2 min of
  clock skew. After that the handshake's database check alone refuses the device, and ``sweep``
  evicts the mark, so the set stays bounded by the revocations of the last 17 minutes.
- **Outgoing queue.** At most 8 messages wait per connection; a 9th closes it with ``1011``.
  An entry may carry an async *written* callback (US6, R-71): ``write_next`` runs it once after
  the frame was handed to the socket. A frame discarded by a close, an overflow or a
  revocation, or whose write failed, never runs it.
- **Commands in flight (US6, R-71).** A connection remembers the command ids posted on it
  (``command_ids``) and the ones not yet settled by an ack or result (``in_flight``, at most
  ``COMMAND_WINDOW``), so a command is posted once per connection and the outbox keeps room for
  replies.
- **Deletion instructions (US8, R-91).** A connection remembers the instruction ids posted on it
  (``instruction_ids``): each is posted once per connection, only while two outbox places stay
  free (no window: instructions are few); the rest follow the next top-up.
- **Token expiry.** ``sweep`` (every second, and from tests through the loop) sends
  ``auth.expiring`` once, 60 s before the access token expires, and closes with ``4401`` at
  expiry. ``extend`` moves the expiry after a valid ``auth.refresh``.
- **Shutdown.** ``shutdown`` closes every socket with ``1001`` and waits up to 5 s.

Single process only (R-02): the registry is in memory, and startup refuses more than one worker.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import logging
import threading
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ogk.platform.clock import Clock
from ogk.platform.web.timestamps import api_timestamp

log = logging.getLogger("ogk.device_gateway")

CLOSE_SHUTDOWN = 1001
CLOSE_SERVER_ERROR = 1011
CLOSE_PROTOCOL = 4400
CLOSE_UNAUTHORIZED = 4401
CLOSE_REVOKED = 4403
CLOSE_REPLACED = 4409
CLOSE_RATE_LIMITED = 4429

OUTBOX_LIMIT = 8
EXPIRING_LEAD = dt.timedelta(seconds=60)
SWEEP_INTERVAL_SEC = 1.0
CLOCK_SKEW = dt.timedelta(minutes=2)
DEFAULT_REVOKED_TTL = dt.timedelta(minutes=15) + CLOCK_SKEW  # composed from ACCESS_TTL
SHUTDOWN_WAIT_SEC = 5.0
COMMAND_WINDOW = 6  # commands posted at a time; 2 of the 8 outbox places stay free for replies
REPLY_ROOM = 2  # deletion instructions are posted only while this many places stay free

Written = Callable[[], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class OutboxEntry:
    text: str
    written: Written | None = None


class Connection:
    """One open socket. Loop thread only."""

    def __init__(self, device_id: uuid.UUID, token_expires_at: dt.datetime) -> None:
        self.device_id = device_id
        self.token_expires_at = token_expires_at
        self.expiring_sent = False
        self.revoked = False
        self.close_code: int | None = None
        self.posted = 0
        self._outbox: deque[OutboxEntry] = deque()
        self.command_ids: set[uuid.UUID] = set()
        self.in_flight: set[uuid.UUID] = set()
        self.instruction_ids: set[uuid.UUID] = set()
        self.has_mail = asyncio.Event()
        self.closing = asyncio.Event()
        self.loop: asyncio.AbstractEventLoop | None = None  # set when registered

    def post(self, text: str, *, written: Written | None = None) -> bool:
        if self.closing.is_set():
            return False
        if len(self._outbox) >= OUTBOX_LIMIT:
            log.warning("outgoing queue full", extra={"event": "ws_outbox_overflow"})
            self.close(CLOSE_SERVER_ERROR)
            return False
        self._outbox.append(OutboxEntry(text, written))
        self.posted += 1
        self.has_mail.set()
        return True

    @property
    def queued(self) -> int:
        return len(self._outbox)

    def take(self) -> str | None:
        entry = self.take_entry()
        return None if entry is None else entry.text

    def take_entry(self) -> OutboxEntry | None:
        if not self._outbox:
            self.has_mail.clear()
            return None
        entry = self._outbox.popleft()
        if not self._outbox:
            self.has_mail.clear()
        return entry

    def post_command(
        self, command_id: uuid.UUID, text: str, *, written: Written | None = None
    ) -> bool:
        """Post a ``command.deliver`` once per connection and within the window. False when it
        was already posted, the window is full (it follows a later top-up) or the post failed."""
        if command_id in self.command_ids or len(self.in_flight) >= COMMAND_WINDOW:
            return False
        if not self.post(text, written=written):
            return False
        self.command_ids.add(command_id)
        self.in_flight.add(command_id)
        return True

    def post_instruction(
        self, instruction_id: uuid.UUID, text: str, *, written: Written | None = None
    ) -> bool:
        """Post a ``deletion.instruction`` once per connection (US8, R-91), only while two outbox
        places stay free for replies; the rest follow a later top-up. False when not posted."""
        if instruction_id in self.instruction_ids or self.queued >= OUTBOX_LIMIT - REPLY_ROOM:
            return False
        if not self.post(text, written=written):
            return False
        self.instruction_ids.add(instruction_id)
        return True

    def close(self, code: int | None) -> None:
        """Ask the endpoint to close with ``code`` (``None``: the client is already gone). The
        first request wins; whatever is still queued is discarded."""
        if self.closing.is_set():
            return
        self.close_code = code
        self._outbox.clear()
        self.closing.set()
        self.has_mail.set()


async def write_next(connection: Connection, send: Callable[[str], Awaitable[None]]) -> bool:
    """The writer's step: hand the next frame to ``send``, then run its written-callback. False
    when nothing is queued. A failing ``send`` propagates and the callback does not run."""
    entry = connection.take_entry()
    if entry is None:
        return False
    await send(entry.text)
    if entry.written is not None:
        await entry.written()
    return True


class ConnectionRegistry:
    def __init__(self, clock: Clock, *, revoked_ttl: dt.timedelta = DEFAULT_REVOKED_TTL) -> None:
        self._clock = clock
        self._revoked_ttl = revoked_ttl
        self._connections: dict[uuid.UUID, Connection] = {}
        self._revoked: dict[uuid.UUID, dt.datetime] = {}  # device id -> mark expiry
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: int | None = None
        # One entry per running application lifespan, newest last. Production has one loop;
        # tests may nest a second application lifespan over the same container.
        self._lifespans: list[tuple[asyncio.AbstractEventLoop, int, asyncio.Task[None]]] = []
        self._accepting = True

    # ------------------------------------------------------------------ loop ownership
    def _bind_loop(self) -> None:
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop, self._loop_thread = loop, threading.get_ident()

    def start(self) -> None:
        """Called on the loop at application startup: binds the loop and starts the sweep."""
        loop = asyncio.get_running_loop()
        self._loop, self._loop_thread = loop, threading.get_ident()
        self._accepting = True
        self._lifespans.append(
            (loop, threading.get_ident(), loop.create_task(self._sweep_forever()))
        )

    async def _sweep_forever(self) -> None:
        while True:
            await asyncio.sleep(SWEEP_INTERVAL_SEC)
            try:
                self.sweep()
            except Exception:  # the sweep must keep running
                log.exception("connection sweep failed", extra={"event": "ws_sweep_failed"})

    def _on_loop(self, fn: Callable[[], None]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed() or threading.get_ident() == self._loop_thread:
            fn()  # on the loop already, or no loop: then no socket is open either
            return
        try:
            loop.call_soon_threadsafe(fn)
        except RuntimeError:  # the loop closed in between
            fn()

    # ------------------------------------------------------------------ any thread
    def terminate(self, device_id: uuid.UUID) -> None:
        """Revoked or removed: close with 4403 and drop everything for the device from now on."""
        self._on_loop(lambda: self._terminate(device_id))

    def notify(self, device_id: uuid.UUID, kind: str, payload: dict[str, Any]) -> None:
        def post() -> None:
            self.post(device_id, kind, payload)

        self._on_loop(post)

    def notify_command(
        self,
        device_id: uuid.UUID,
        command_id: uuid.UUID,
        payload: dict[str, Any],
        written: Written | None = None,
    ) -> None:
        """Post ``command.deliver`` to the device's connection, if any, within its window."""

        def post() -> None:
            connection = self.open_connection(device_id)
            if connection is not None:
                self.post_command(connection, command_id, payload, written)

        self._on_loop(post)

    def has_connection(self, device_id: uuid.UUID) -> bool:
        """Any thread: whether the device may have an open socket (a hint; posts re-check)."""
        return device_id in self._connections

    def notify_instructions(
        self,
        device_id: uuid.UUID,
        posts: list[tuple[uuid.UUID, dict[str, Any], Written | None]],
    ) -> None:
        """Post ``deletion.instruction`` frames to the device's connection, if any (R-91)."""

        def post() -> None:
            connection = self.open_connection(device_id)
            if connection is None:
                return
            for instruction_id, payload, written in posts:
                text = self.envelope("deletion.instruction", payload)
                if not connection.post_instruction(instruction_id, text, written=written):
                    return

        self._on_loop(post)

    def cancel_command(self, device_id: uuid.UUID, command_id: uuid.UUID, reason: str) -> None:
        """Best effort ``command.cancelled`` (websocket §6.5); frees its place in the window."""

        def post() -> None:
            connection = self.open_connection(device_id)
            if connection is not None:
                connection.in_flight.discard(command_id)
                connection.post(
                    self.envelope(
                        "command.cancelled", {"command_id": str(command_id), "reason": reason}
                    )
                )

        self._on_loop(post)

    # ------------------------------------------------------------------ loop thread only
    def envelope(self, kind: str, payload: dict[str, Any]) -> str:
        return json.dumps(
            {
                "type": kind,
                "id": str(uuid.uuid4()),
                "ts": api_timestamp(self._clock.now()),
                "payload": payload,
            },
            separators=(",", ":"),
        )

    def is_revoked(self, device_id: uuid.UUID) -> bool:
        until = self._revoked.get(device_id)
        return until is not None and self._clock.now() < until

    def revoked_count(self) -> int:
        """Revocation marks held in memory (bounded by the TTL)."""
        return len(self._revoked)

    def _evict(self, now: dt.datetime) -> None:
        for device_id in [d for d, until in self._revoked.items() if now >= until]:
            del self._revoked[device_id]

    def register(self, connection: Connection) -> bool:
        """False (and nothing registered) for a revoked device or during shutdown."""
        self._bind_loop()
        connection.loop = asyncio.get_running_loop()
        if not self._accepting or self.is_revoked(connection.device_id):
            return False
        older = self._connections.get(connection.device_id)
        if older is not None:
            older.close(CLOSE_REPLACED)
        self._connections[connection.device_id] = connection
        return True

    def unregister(self, connection: Connection) -> None:
        if self._connections.get(connection.device_id) is connection:
            del self._connections[connection.device_id]

    def open_connection(self, device_id: uuid.UUID) -> Connection | None:
        if self.is_revoked(device_id):
            return None
        connection = self._connections.get(device_id)
        if connection is None or connection.revoked:
            return None
        return connection

    def post(self, device_id: uuid.UUID, kind: str, payload: dict[str, Any]) -> bool:
        connection = self.open_connection(device_id)
        if connection is None:
            return False
        return connection.post(self.envelope(kind, payload))

    def post_command(
        self,
        connection: Connection,
        command_id: uuid.UUID,
        payload: dict[str, Any],
        written: Written | None = None,
    ) -> bool:
        """Loop thread: ``command.deliver`` with the server's time at posting (§6.4)."""
        body = {**payload, "server_time": api_timestamp(self._clock.now())}
        return connection.post_command(
            command_id, self.envelope("command.deliver", body), written=written
        )

    def connection_count(self) -> int:
        return len(self._connections)

    def largest_queue(self) -> int:
        """The longest outbox among open connections (never above 8)."""
        return max((c.queued for c in self._connections.values()), default=0)

    def posted(self, device_id: uuid.UUID) -> int:
        """Messages accepted for the device's open connection after ``hello`` (0 without one)."""
        connection = self._connections.get(device_id)
        return 0 if connection is None else connection.posted

    def extend(self, connection: Connection, token_expires_at: dt.datetime) -> None:
        connection.token_expires_at = token_expires_at
        connection.expiring_sent = False

    def sweep(self) -> None:
        now = self._clock.now()
        self._evict(now)
        for connection in list(self._connections.values()):
            if now >= connection.token_expires_at:
                connection.close(CLOSE_UNAUTHORIZED)
            elif (
                now >= connection.token_expires_at - EXPIRING_LEAD and not connection.expiring_sent
            ):
                connection.expiring_sent = True
                connection.post(
                    self.envelope(
                        "auth.expiring",
                        {"token_expires_at": api_timestamp(connection.token_expires_at)},
                    )
                )

    def _terminate(self, device_id: uuid.UUID) -> None:
        now = self._clock.now()
        self._evict(now)
        self._revoked[device_id] = now + self._revoked_ttl
        connection = self._connections.pop(device_id, None)
        if connection is not None:
            connection.revoked = True
            connection.close(CLOSE_REVOKED)

    async def shutdown(self) -> None:
        """Stop accepting, close this loop's sockets with 1001, wait up to 5 s for them to go."""
        loop = asyncio.get_running_loop()
        mine = [entry for entry in self._lifespans if entry[0] is loop]
        self._lifespans = [entry for entry in self._lifespans if entry[0] is not loop]
        for _, _, timer in mine:
            timer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await timer
        if self._lifespans:  # an outer lifespan is still running: hand the registry back to it
            self._loop, self._loop_thread, _ = self._lifespans[-1]
        else:
            self._accepting = False
        closing = [c for c in self._connections.values() if c.loop is loop]
        for connection in closing:
            connection.close(CLOSE_SHUTDOWN)
        waited = 0.0
        while waited < SHUTDOWN_WAIT_SEC and any(
            self._connections.get(c.device_id) is c for c in closing
        ):
            await asyncio.sleep(0.01)
            waited += 0.01
