"""Repository of the ``commands`` module, implemented by its infrastructure."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Protocol

from ogk.modules.commands.domain.command import Command


class IdempotencyKeyTaken(Exception):
    """Another request committed a command with the same key first (the unique key)."""


class CommandRepository(Protocol):
    def add(
        self, command: Command, *, idempotency_key: str | None, request_hash: bytes | None
    ) -> None: ...

    def by_idempotency_key(
        self, user_id: uuid.UUID, key: str
    ) -> tuple[Command, bytes | None] | None: ...

    def get(self, parent_id: uuid.UUID, command_id: uuid.UUID) -> Command | None: ...

    def for_device(self, device_id: uuid.UUID, command_id: uuid.UUID) -> Command | None: ...

    def unacknowledged(self, device_id: uuid.UUID, now: dt.datetime, limit: int) -> list[Command]:
        """``PENDING`` and ``DELIVERED`` commands not yet due, in ``seq`` order."""
        ...

    def delete_completed_before(self, cutoff: dt.datetime, limit: int) -> int:
        """Delete at most ``limit`` terminal commands with ``completed_at < cutoff``."""
        ...

    def expire_due(self, now: dt.datetime, device_id: uuid.UUID | None = None) -> int:
        """Store every open command due at ``now`` (of one device, or all) as ``EXPIRED`` by
        ``EXPIRY``, completed at its ``expires_at``. Returns the number of commands."""
        ...

    def save_transition(self, seen_status: str, command: Command) -> bool:
        """Write the command's new state if its stored status is still ``seen_status``."""
        ...

    def page(
        self,
        parent_id: uuid.UUID,
        device_id: uuid.UUID,
        *,
        after: tuple[dt.datetime, uuid.UUID] | None,
        limit: int,
    ) -> tuple[list[Command], bool]: ...

    def supersede_open_lock_family(
        self, device_id: uuid.UUID, by: uuid.UUID, now: dt.datetime
    ) -> list[uuid.UUID]: ...
