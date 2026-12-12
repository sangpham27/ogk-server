"""Repository interfaces of the activity module, implemented by its infrastructure."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Protocol

from ogk.modules.activity.domain.events import Verdict


class EventStore(Protocol):
    """Events and their sync records, inside the caller's write unit of work."""

    def known(self, device_id: uuid.UUID, event_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """The ``event_id``s already recorded for this device (ACCEPTED or DISCARDED)."""
        ...

    def add(
        self,
        device_id: uuid.UUID,
        items: Sequence[tuple[uuid.UUID, Verdict]],
        *,
        received_at: dt.datetime,
    ) -> None:
        """Store the ACCEPTED events (subject encrypted and indexed) and record the ACCEPTED and
        DISCARDED ``event_id``s. Other outcomes are ignored."""
        ...

    def delete_events_before(self, cutoff: dt.datetime, limit: int) -> int:
        """Delete at most ``limit`` events with ``ts < cutoff``; the number deleted."""
        ...

    def delete_sync_records_before(self, cutoff: dt.datetime, limit: int) -> int:
        """Delete at most ``limit`` sync records with ``event_ts < cutoff``; the number deleted."""
        ...
