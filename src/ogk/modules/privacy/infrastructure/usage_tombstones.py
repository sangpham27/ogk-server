"""Privacy's answers about a child's deleted ranges (FR-082, FR-127; research R-90; T413, T191).

- ``deleted_ranges``: the child's tombstones as ``(start or None, end)``, read once per event
  batch by activity's ingestion (``privacy.public``; activity is the higher layer).
- ``TombstoneUsageFilter``: the consumer-owned ``UsageTombstones`` port of ``devices`` (the
  lower layer), bound in ``bootstrap``: which reported local dates a heartbeat must discard.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterable
from zoneinfo import ZoneInfo

from sqlalchemy import select

from ogk.modules.privacy.infrastructure.models import TombstoneRow
from ogk.modules.privacy.infrastructure.repositories import to_tombstone
from ogk.platform.db.uow import UnitOfWork


def deleted_ranges(
    uow: UnitOfWork, child_id: uuid.UUID
) -> list[tuple[dt.datetime | None, dt.datetime]]:
    rows = uow.session.execute(
        select(TombstoneRow.range_start, TombstoneRow.range_end).where(
            TombstoneRow.child_id == child_id
        )
    ).all()
    return [(start, end) for start, end in rows]


class TombstoneUsageFilter:
    def discarded_dates(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        dates: Iterable[dt.date],
        time_zone: ZoneInfo,
        now: dt.datetime,
    ) -> set[dt.date]:
        """The dates a tombstone covers, except the deletion day while it is still today."""
        wanted = set(dates)
        if not wanted:
            return set()
        rows = uow.session.scalars(select(TombstoneRow).where(TombstoneRow.child_id == child_id))
        tombstones = [to_tombstone(r) for r in rows]
        return {
            day for day in wanted if any(t.discards_usage(day, time_zone, now) for t in tombstones)
        }
