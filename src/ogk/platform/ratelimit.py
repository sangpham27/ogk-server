"""In-memory sliding-window rate limiter (research R-09; Constitution VI).

Counters live in the single process (research R-02) and reset on restart, which is acceptable
because account lockout is persisted separately. Keys are trusted client IPs or device ids.
"""

from __future__ import annotations

import math
import threading
from collections import deque
from dataclasses import dataclass

from ogk.platform.clock import Clock


@dataclass(frozen=True, slots=True)
class RateDecision:
    allowed: bool
    retry_after_seconds: int = 0


class SlidingWindowRateLimiter:
    def __init__(self, clock: Clock, *, limit: int, window_seconds: float) -> None:
        if limit < 1 or window_seconds <= 0:
            raise ValueError("limit and window must be positive")
        self._clock = clock
        self._limit = limit
        self._window = window_seconds
        self._hits: dict[str | None, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str | None) -> RateDecision:
        now = self._clock.now().timestamp()
        with self._lock:
            window = self._hits.setdefault(key, deque())
            while window and window[0] <= now - self._window:
                window.popleft()
            if len(window) >= self._limit:
                retry = math.ceil(window[0] + self._window - now)
                return RateDecision(False, max(1, retry))
            window.append(now)
            if not window:  # pragma: no cover - defensive
                del self._hits[key]
            return RateDecision(True)
