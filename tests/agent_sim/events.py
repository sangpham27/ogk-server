"""When the simulated agent uploads its event queue (tasks T152; agent-sync-protocol §7,
Contract Pack v1.4.1).

The queue itself lives in ``AgentState.event_queue`` (persisted, each event with the
``event_id`` fixed when it was queued). An upload is due:

- at 100 queued events,
- 5 minutes after the last upload (or after the first event was queued), or
- on a reconnect,

and never while a 429 or 503 backoff is running. The upload itself is
``SimulatedAgent.upload_events``.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable

UPLOAD_AT = 100
INTERVAL = dt.timedelta(minutes=5)
MAX_BATCH = 500


class EventSchedule:
    def __init__(self, now: Callable[[], dt.datetime]) -> None:
        self.now = now
        self._since: dt.datetime | None = None  # last upload, or the first queued event
        self.retry_at: dt.datetime | None = None

    def queued(self) -> None:
        """An event was queued: the 5-minute timer starts if it is not running."""
        if self._since is None:
            self._since = self.now()

    def due(self, queued: int, *, reconnected: bool = False) -> bool:
        if queued == 0:
            return False
        if self.retry_at is not None and self.now() < self.retry_at:
            return False
        if self.retry_at is not None:
            return True  # the backoff ran out: retry now
        timer_ran_out = self._since is not None and self.now() - self._since >= INTERVAL
        return reconnected or queued >= UPLOAD_AT or timer_ran_out

    def uploaded(self, remaining: int) -> None:
        self.retry_at = None
        self._since = self.now() if remaining else None

    def back_off(self, seconds: float) -> None:
        self.retry_at = self.now() + dt.timedelta(seconds=seconds)

    def retry_in(self) -> float | None:
        if self.retry_at is None:
            return None
        return max(0.0, (self.retry_at - self.now()).total_seconds())
