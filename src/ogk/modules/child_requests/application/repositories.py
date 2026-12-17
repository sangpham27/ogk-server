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

    def get(self, request_id: uuid.UUID) -> ChildRequest | None: ...

    def page(
        self,
        *,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        status: str | None,
        now: dt.datetime,
        after: tuple[dt.datetime, uuid.UUID] | None,
        limit: int,
    ) -> tuple[list[ChildRequest], bool]:
        """The child's requests, newest first, filtered by the status reads show at ``now``."""
        ...

    def decide(
        self,
        request_id: uuid.UUID,
        *,
        status: str,
        by: uuid.UUID,
        note: str | None,
        now: dt.datetime,
    ) -> bool:
        """The conditional transition: only a live pending request (``created_at > now - 30 d``)
        moves; False when no row did (resolved, expired or overdue)."""
        ...

    def expire_overdue(self, cutoff: dt.datetime, limit: int) -> int:
        """Up to ``limit`` pending requests with ``created_at <= cutoff``, oldest first, stored
        ``EXPIRED`` with ``decided_at = created_at + 30 d``; the number changed."""
        ...
