"""The simulated agent's usage reporter (tasks T319; R-25, R-45; agent-sync-protocol §6).

Seconds of active use are counted per local date of the child's time zone, on an injectable clock
(``now``), so tests drive days and heartbeats without sleeping. A heartbeat carries today's
running counter as ``usage`` and up to 7 earlier dates as ``usage_backfill`` (oldest first).

On a heartbeat answered 422 ``VALIDATION_FAILED`` (Contract Pack v1.3.2, v1.3.6):

- a named ``usage_backfill[i]...`` entry is dropped (that date is removed);
- a named ``usage`` (today) is **never** reset or lowered locally: from then on the *reported*
  value for that date is clamped into 0 - 86 400, while the local counter keeps counting and
  enforcement keeps using it (``used_today``). Resetting it would hand the child a fresh daily
  quota; the server keeps the maximum it has stored, so the clamped report never lowers it.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from typing import Any
from zoneinfo import ZoneInfo

MAX_BACKFILL = 7
MAX_USED_SEC = 86_400
BACKFILL_FIELD = re.compile(r"^usage_backfill\[(\d+)\]")


class UsageReporter:
    def __init__(self, now: Callable[[], dt.datetime], time_zone: str) -> None:
        self._now = now
        self._zone = ZoneInfo(time_zone)
        self._days: dict[dt.date, int] = {}
        self._clamped: set[dt.date] = set()  # dates whose report is clamped after a 422

    def today(self) -> dt.date:
        return self._now().astimezone(self._zone).date()

    def add(self, seconds: int) -> None:
        """Count active seconds on today's counter."""
        day = self.today()
        self._days[day] = self._days.get(day, 0) + seconds

    def record(self, local_date: dt.date, used_sec: int) -> None:
        """Set a day's value as the agent holds it (also an invalid one, for tests)."""
        self._days[local_date] = used_sec

    def local_date(self, instant: dt.datetime) -> dt.date:
        return instant.astimezone(self._zone).date()

    def forget(self, first: dt.date | None, last: dt.date, *, keep: dt.date | None) -> None:
        """Delete the days ``first`` (no ``first``: from the beginning) to ``last``, except
        ``keep`` (today's counter, which enforcement keeps using; agent-sync §8)."""
        self._days = {
            day: used
            for day, used in self._days.items()
            if day == keep or not ((first is None or first <= day) and day <= last)
        }

    def clear(self) -> None:
        self._days.clear()
        self._clamped.clear()

    def history(self) -> dict[dt.date, int]:
        return dict(self._days)

    def used_today(self) -> int:
        """The local count enforcement uses; a 422 never changes it."""
        return self._days.get(self.today(), 0)

    def _reported(self, day: dt.date) -> int:
        value = self._days.get(day, 0)
        return min(max(value, 0), MAX_USED_SEC) if day in self._clamped else value

    def payload(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        today = self.today()
        oldest = today - dt.timedelta(days=MAX_BACKFILL)
        earlier = sorted(d for d in self._days if oldest <= d < today)[-MAX_BACKFILL:]
        usage = {"local_date": today.isoformat(), "used_sec": self._reported(today)}
        backfill = [{"local_date": d.isoformat(), "used_sec": self._days[d]} for d in earlier]
        return usage, backfill

    def drop(
        self, fields: list[str], usage: dict[str, Any], backfill: list[dict[str, Any]]
    ) -> None:
        """Remove the entries a 422 named, from what was sent."""
        for name in fields:
            match = BACKFILL_FIELD.match(name)
            if match is not None and int(match.group(1)) < len(backfill):
                day = dt.date.fromisoformat(backfill[int(match.group(1))]["local_date"])
                self._days.pop(day, None)
            elif name == "usage" or name.startswith("usage."):
                self._clamped.add(dt.date.fromisoformat(usage["local_date"]))
