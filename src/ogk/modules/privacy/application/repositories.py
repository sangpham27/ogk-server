"""Repository of the ``privacy`` module, implemented by its infrastructure."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Protocol

from ogk.modules.privacy.domain.deletion import (
    DeletionRequest,
    DeviceDeletionInstruction,
    InstructionMessage,
    Tombstone,
)


class IdempotencyKeyTaken(Exception):
    """Another request of the household committed a deletion with the same key first."""


class DeletionRepository(Protocol):
    def add(
        self,
        request: DeletionRequest,
        tombstone: Tombstone,
        instructions: Sequence[DeviceDeletionInstruction],
        *,
        idempotency_key: str | None,
        request_hash: bytes | None,
    ) -> None: ...

    def by_idempotency_key(
        self, parent_id: uuid.UUID, key: str
    ) -> tuple[DeletionRequest, bytes | None] | None: ...

    def get(self, parent_id: uuid.UUID, deletion_id: uuid.UUID) -> DeletionRequest | None: ...

    def instructions(self, deletion_id: uuid.UUID) -> list[DeviceDeletionInstruction]:
        """The request's instructions in device order."""
        ...

    def page(
        self,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        *,
        after: tuple[dt.datetime, uuid.UUID] | None,
        limit: int,
    ) -> tuple[list[DeletionRequest], bool]:
        """Newest first."""
        ...

    def record_journal_seq(self, deletion_id: uuid.UUID, seq: int) -> None:
        """Store the request's journal sequence and raise the database's applied sequence."""
        ...

    def in_progress(self, limit: int) -> list[DeletionRequest]:
        """``IN_PROGRESS`` requests, oldest first."""
        ...

    def tombstone_of(self, deletion_id: uuid.UUID) -> Tombstone | None: ...

    def complete(self, deletion_id: uuid.UUID, now: dt.datetime) -> bool:
        """``IN_PROGRESS → COMPLETED`` if still in progress (a conditional update)."""
        ...

    def open_day_ends(self, limit: int) -> list[tuple[Tombstone, uuid.UUID | None]]:
        """Tombstones whose deletion day is not yet cleared, with the request's household
        (None once the request is gone)."""
        ...

    def clear_day_end(self, tombstone_id: uuid.UUID, now: dt.datetime) -> bool: ...

    # ------------------------------------------------------------------ instructions (R-91)
    def open_messages(self, device_id: uuid.UUID) -> list[InstructionMessage]:
        """The device's open instructions (``PENDING``, ``DELIVERED``), oldest request first."""
        ...

    def mark_delivered(
        self, device_id: uuid.UUID, instruction_ids: Sequence[uuid.UUID], now: dt.datetime
    ) -> int:
        """``PENDING → DELIVERED`` for those still pending (a conditional update)."""
        ...

    def device_instruction(
        self, device_id: uuid.UUID, instruction_id: uuid.UUID
    ) -> DeviceDeletionInstruction | None:
        """The instruction if it names this device; None for another device's or an unknown."""
        ...

    def stale_child_devices(self, before: dt.datetime, limit: int) -> list[uuid.UUID]:
        """Devices with an open ``CHILD`` instruction whose request was created before
        ``before`` (the 30-day revocation, R-92)."""
        ...

    def child_deletion_finished(self, child_id: uuid.UUID) -> bool:
        """No ``CHILD`` request of the child is unfinished: it is ``COMPLETED``, or already gone
        with ``retention_privacy`` (R-92, R-95). Asked only for a deleted child."""
        ...

    def delete_tombstones_before(self, cutoff: dt.datetime, limit: int) -> int:
        """At most ``limit`` tombstones with ``range_end < cutoff`` (R-95)."""
        ...

    def delete_retired_requests(self, cutoff: dt.datetime, limit: int) -> int:
        """At most ``limit`` requests ``COMPLETED`` before ``cutoff`` with every instruction
        closed before it (the instructions cascade; R-95)."""
        ...

    def exists(self, deletion_id: uuid.UUID) -> bool:
        """The request is on record (any household): the journal replay's check (R-93)."""
        ...

    def applied_seq(self) -> int:
        """``deletion_journal_state.applied_seq`` (``H``)."""
        ...

    def raise_applied_seq(self, seq: int) -> None: ...

    def in_progress_count(self) -> int: ...

    def unjournaled(self, limit: int) -> list[tuple[DeletionRequest, dt.date]]:
        """Requests without ``journal_seq`` (the crash gap), with their journal date."""
        ...

    def scope_of(self, instruction_id: uuid.UUID) -> str | None:
        """The scope of the instruction's request (``ACTIVITY`` or ``CHILD``)."""
        ...

    def confirm(self, instruction_id: uuid.UUID, now: dt.datetime) -> bool:
        """Open → ``CONFIRMED`` (``confirmed_at`` and ``closed_at`` = now), conditionally."""
        ...

    def close_open(self, device_id: uuid.UUID, now: dt.datetime) -> int:
        """Every open instruction of the device → ``UNCONFIRMABLE`` (``closed_at`` = now)."""
        ...
