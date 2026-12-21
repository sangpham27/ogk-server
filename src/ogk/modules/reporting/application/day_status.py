"""Per-day availability for a report range (tasks T216; US11, FR-138, FR-139).

A local calendar day is UNAVAILABLE when it is beyond retention or overlaps a deletion tombstone;
RETENTION wins over DELETED (FR-138). Availability is decided before any activity is read, so an
unavailable day contributes nothing and the report never asks activity about it.
"""

from __future__ import annotations

import datetime as dt

from ogk.modules.reporting.domain.values import UnavailableReason
from ogk.shared.domain.value_objects import LocalDate, TimeZone

RETENTION_DAYS = 90

TombstoneRange = tuple[dt.datetime | None, dt.datetime]


class DayStatusEvaluator:
    """Decides whether a local day is available, DELETED, or beyond RETENTION."""

    def __init__(
        self, time_zone: TimeZone, today: dt.date, tombstones: list[TombstoneRange]
    ) -> None:
        self._tz = time_zone
        self._today = today
        self._tombstones = tombstones

    def reason(self, day: dt.date) -> UnavailableReason | None:
        """The UNAVAILABLE reason for ``day``, or None when the day is available. RETENTION (the
        day starts more than 90 days before today in the child's time zone) wins over DELETED."""
        if (self._today - day).days > RETENTION_DAYS:
            return UnavailableReason.RETENTION
        if self._overlaps_tombstone(day):
            return UnavailableReason.DELETED
        return None

    def _overlaps_tombstone(self, day: dt.date) -> bool:
        start, end = self._tz.day_bounds(LocalDate(day))
        day_start, day_end = start.value, end.value
        for tomb_start, tomb_end in self._tombstones:
            if day_start < tomb_end and (tomb_start is None or tomb_start < day_end):
                return True
        return False
