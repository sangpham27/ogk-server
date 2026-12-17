"""Repository of the ``child_requests`` module, implemented by its infrastructure."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Protocol

from ogk.modules.child_requests.domain.request import ChildRequest


class IdempotencyKeyTaken(Exception):
    """Another submission from the device committed a request with the same key first."""


class RequestRepository(Protocol):
    def add(
        self, request: ChildRequest, *, idempotency_key: str | None, request_hash: bytes | None
    ) -> None:
        """Insert; ``IdempotencyKeyTaken`` when ``(device_id, idempotency_key)`` exists."""
        ...

    def live_pending_count(self, device_id: uuid.UUID, kind: str, now: dt.datetime) -> int:
        """Pending requests of the type on the device with ``created_at > now - 30 d``."""
        ...

    def by_idempotency_key(
        self, device_id: uuid.UUID, key: str
    ) -> tuple[ChildRequest, bytes | None] | None: ...
