"""The simulated agent's usage reporter (tasks T319; R-25, R-45; agent-sync-protocol §6).

Seconds of active use are counted per local date of the child's time zone, on an injectable clock
(``now``), so tests drive days and heartbeats without sleeping. A heartbeat carries today's
running counter as ``usage`` and up to 7 earlier dates as ``usage_backfill`` (oldest first).

On a heartbeat answered 422 ``VALIDATION_FAILED`` the agent drops exactly the entries named in
``details[].field`` (Contract Pack v1.3.2): a ``usage_backfill[i]...`` field removes that date;
``usage`` itself cannot be left out of a heartbeat, so a named ``usage`` resets today's counter
to 0 (the server keeps the maximum it has already stored).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from typing import Any
from zoneinfo import ZoneInfo

MAX_BACKFILL = 7
BACKFILL_FIELD = re.compile(r"^usage_backfill\[(\d+)\]")


class UsageReporter:
    def __init__(self, now: Callable[[], dt.datetime], time_zone: str) -> None:
        self._now = now
        self._zone = ZoneInfo(time_zone)
        self._days: dict[dt.date, int] = {}

    def today(self) -> dt.date:
        return self._now().astimezone(self._zone).date()

    def add(self, seconds: int) -> None:
        """Count active seconds on today's counter."""
        day = self.today()
        self._days[day] = self._days.get(day, 0) + seconds

    def record(self, local_date: dt.date, used_sec: int) -> None:
        """Set a day's value as the agent holds it (also an invalid one, for tests)."""
        self._days[local_date] = used_sec

    def history(self) -> dict[dt.date, int]:
        return dict(self._days)

    def payload(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        today = self.today()
        oldest = today - dt.timedelta(days=MAX_BACKFILL)
        earlier = sorted(d for d in self._days if oldest <= d < today)[-MAX_BACKFILL:]
        usage = {"local_date": today.isoformat(), "used_sec": self._days.get(today, 0)}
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
                self._days[dt.date.fromisoformat(usage["local_date"])] = 0
