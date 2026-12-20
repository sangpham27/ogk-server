"""Shared performance measurement harness (task T126; U2).

Every perf test records repeated trials in a ``Measurement`` and writes one JSON report:

- ``clock`` says what the values measure: ``"wall"`` (``time.perf_counter``) or ``"virtual"``
  (the injected ``FakeClock``, for paths whose waiting is simulated, never slept);
- ``summary`` holds ``n``, ``min``, ``p50``, ``p95`` and ``max`` (nearest-rank percentiles) and
  the asserted ``limit``;
- the report goes to ``$OGK_PERF_REPORT_DIR`` (default ``build/perf``, ignored by git); the gate
  run copies the files into ``docs/evidence/perf/``.

``rss_bytes()`` reads the process's resident set size from the operating system (Windows
``GetProcessMemoryInfo``, macOS ``resource.getrusage``, Linux ``/proc/self/statm``) without a
third-party package.

**macOS note**: ``resource.getrusage(RUSAGE_SELF).ru_maxrss`` is the *peak* RSS (high-water mark)
in bytes, not the current RSS.  It is monotonically non-decreasing, so ``rss_bytes() - before``
measures how much the peak grew during a code section, not how much current RSS grew.  Memory-
growth tests that subtract a before/after snapshot (``test_event_batches.py``,
``test_ws_memory.py``, ``test_restart_herd.py``) will underestimate growth on macOS if the
high-water mark was already
reached during warm-up before the snapshot; the hard assertion in ``test_event_batches.py`` may
pass trivially.  These tests remain correct and conservative on Linux.  Run them on Linux (CI) for
accurate enforcement.
"""

from __future__ import annotations

import ctypes
import datetime as dt
import json
import math
import os
import platform
import resource as _resource
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_REPORT_DIR = Path("build") / "perf"


def report_dir() -> Path:
    return Path(os.environ.get("OGK_PERF_REPORT_DIR", str(DEFAULT_REPORT_DIR)))


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile (p in 0..100) of a non-empty sample."""
    if not values:
        raise ValueError("no values")
    if not 0 <= p <= 100:
        raise ValueError("p must be within 0..100")
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


@dataclass
class Measurement:
    name: str
    unit: str
    clock: str  # "wall" or "virtual"
    limit: float | None = None
    description: str = ""
    trials: list[dict[str, Any]] = field(default_factory=list)

    def record(self, value: float, **extra: Any) -> None:
        self.trials.append({"trial": len(self.trials) + 1, "value": value, **extra})

    @property
    def values(self) -> list[float]:
        return [float(t["value"]) for t in self.trials]

    def summary(self) -> dict[str, Any]:
        values = self.values
        return {
            "n": len(values),
            "min": min(values),
            "p50": percentile(values, 50),
            "p95": percentile(values, 95),
            "max": max(values),
            "limit": self.limit,
        }

    def report(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "unit": self.unit,
            "clock": self.clock,
            "created_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "python": sys.version.split()[0],
            "platform": platform.system(),
            "summary": self.summary(),
            "trials": self.trials,
        }

    def write(self, directory: Path | None = None) -> Path:
        target = directory or report_dir()
        target.mkdir(parents=True, exist_ok=True)
        path = target / f"{self.name}.json"
        path.write_text(json.dumps(self.report(), indent=2, sort_keys=True), encoding="utf-8")
        return path


def run_trials(measurement: Measurement, n: int, trial: Callable[[int], float]) -> Measurement:
    """Run ``trial(i)`` ``n`` times and record each returned value."""
    for i in range(n):
        measurement.record(trial(i))
    return measurement


@contextmanager
def stopwatch() -> Iterator[Callable[[], float]]:
    """Wall-clock seconds since entering, readable inside and after the block."""
    start = time.perf_counter()
    end: list[float] = []
    try:
        yield lambda: (end[0] if end else time.perf_counter()) - start
    finally:
        end.append(time.perf_counter())


class _MemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def rss_bytes() -> int:
    """The current process's resident set size (working set on Windows)."""
    if os.name == "nt":
        counters = _MemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        windll = getattr(ctypes, "windll")  # noqa: B009 - absent outside Windows
        current = windll.kernel32.GetCurrentProcess
        current.restype = ctypes.c_void_p  # a pseudo-handle; 64-bit wide
        query = windll.psapi.GetProcessMemoryInfo
        query.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MemoryCounters), ctypes.c_ulong]
        if not query(current(), ctypes.byref(counters), counters.cb):
            raise OSError("GetProcessMemoryInfo failed")
        return int(counters.WorkingSetSize)
    if sys.platform == "darwin":
        # ru_maxrss is the peak RSS in bytes on macOS (not current RSS).
        # Delta measurements underestimate growth; see module docstring.
        return int(_resource.getrusage(_resource.RUSAGE_SELF).ru_maxrss)
    pages = int(Path("/proc/self/statm").read_text(encoding="ascii").split()[1])  # type: ignore[unreachable]
    return pages * int(getattr(os, "sysconf")("SC_PAGE_SIZE"))  # noqa: B009 - POSIX only
