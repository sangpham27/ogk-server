"""Ports of the ``privacy`` module (research R-33, R-89, R-91).

``InstructionNotifier`` is called after a deletion's transaction commits: the device gateway
binds it (T193) to post ``deletion.instruction`` to a connected agent; an agent that misses the
push still receives every open instruction after ``hello``, after each WebSocket heartbeat, or in
its REST heartbeat. ``DeletionKick`` asks
the ``privacy_deletions`` job to run soon (bound with the job, T412).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Protocol

from ogk.modules.privacy.domain.journal import JournalContents, JournalEntry, NewJournalEntry
from ogk.platform.db.uow import UnitOfWork


class InstructionNotifier(Protocol):
    def post(self, device_ids: Sequence[uuid.UUID]) -> None:
        """Offer the devices' open instructions to their connected agents (best effort)."""
        ...


class NoInstructionNotifier:
    """Pushes nothing (compositions without sockets, and tests that simulate a lost push)."""

    def post(self, device_ids: Sequence[uuid.UUID]) -> None:  # noqa: ARG002 - pushes nothing
        return None


class DeletionKick(Protocol):
    """Asks the ``privacy_deletions`` job to run soon (T412)."""

    def __call__(self) -> None:
        """Best effort, in the background, only while the scheduler runs; never blocks."""
        ...

    def run_now(self) -> bool:
        """Run the job in the caller's thread (False when another run holds the lease)."""
        ...


class NoKick:
    """Kicks nothing: the job runs on its own schedule (before the jobs are registered)."""

    def __call__(self) -> None:
        return None

    def run_now(self) -> bool:
        return False


class ActivityDataEraser(Protocol):
    """The ``activity`` module's part of a deletion (R-89): ``privacy`` (layer 6) cannot import
    ``activity`` (layer 7), so it owns this port and ``bootstrap`` binds activity's adapter."""

    def delete_events(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        start: dt.datetime | None,
        end: dt.datetime,
        limit: int,
    ) -> int:
        """Delete at most ``limit`` of the child's events with ``start <= ts <= end`` (no start:
        from the beginning); their sync records are kept with ``activity_event_id`` NULL."""
        ...


class DeletionJournalPort(Protocol):
    """The deletion journal file (R-93), implemented by ``infrastructure.journal``."""

    def append(self, new: NewJournalEntry) -> JournalEntry: ...

    def read(self) -> JournalContents: ...

    def prune(self, cutoff: dt.datetime) -> int: ...


class CommandsEraser(Protocol):
    """The ``commands`` module's part of a child deletion (R-92): ``privacy`` and ``commands``
    are independent modules of one layer, so ``privacy`` owns this port and ``bootstrap`` binds
    commands' adapter."""

    def delete_open(self, uow: UnitOfWork, device_ids: Sequence[uuid.UUID]) -> int:
        """Delete the devices' open commands (inside the child deletion's transaction)."""
        ...

    def delete_some(self, uow: UnitOfWork, device_ids: Sequence[uuid.UUID], limit: int) -> int:
        """Delete at most ``limit`` of the devices' remaining commands (the job, in chunks)."""
        ...


class ChildRequestsEraser(Protocol):
    """The ``child_requests`` module's part of a child deletion (US10, T440; research R-101):
    ``privacy`` owns this port and ``bootstrap`` binds the adapter. Never called for an
    activity-data deletion: requests are not activity data (R-26)."""

    def delete_some(self, uow: UnitOfWork, child_id: uuid.UUID, limit: int) -> int:
        """Delete at most ``limit`` of the child's requests (the job, in chunks)."""
        ...
