#!/usr/bin/env python3
"""Benchmark report queries against a scratch database built from the real schema.

Creates a temporary directory, applies migrations via ``alembic upgrade head``,
seeds 500 000 activity_events (100 000 for the target child across 2 devices over
90 days with real AES-GCM encryption and HMAC blind indexes), times each of the
four report queries (whole-child and device-filtered variants) with at least 25
trials per query, prints min/max/p95 per query and peak RSS, then deletes the
temp folder on exit.

Runs at reduced CPU priority (nice +19) and refuses to touch any path under
``/var/lib/ogk``.

Usage::

    uv run python scripts/bench_reports.py
"""

from __future__ import annotations

import contextlib
import datetime as dt
import functools
import math
import os
import random
import resource
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from ogk.platform.security.cipher import FieldCipher
from ogk.platform.security.hmac_index import BlindIndexer

# ---------------------------------------------------------------------------
# Safety
# ---------------------------------------------------------------------------

# Both the literal path and its resolved form (where ``/var`` is a symlink — ``/private/var`` on
# macOS — the two differ), so the guard holds on the Linux VPS and on a developer's machine alike.
_VAR_LIB_OGK_BASES = (Path("/var/lib/ogk"), Path("/var/lib/ogk").resolve())


class ProductionPathRefused(Exception):
    """A benchmark path resolved inside /var/lib/ogk; nothing was created or touched."""


def _is_under(candidate: Path) -> bool:
    return any(candidate == base or base in candidate.parents for base in _VAR_LIB_OGK_BASES)


def _guard(path: str | Path) -> None:
    """Refuse any path under ``/var/lib/ogk`` before any other action (the live data directory).

    The check runs on BOTH forms independently: ``os.path.normpath`` (lexical, catches ``..``
    traversal) and ``pathlib.Path.resolve`` (follows symlinks), so neither a crafted relative path
    nor a symlink into the live tree slips through. Raises before the caller creates anything.
    """
    normalized = Path(os.path.normpath(os.path.abspath(path)))
    resolved = Path(path).resolve()
    if _is_under(normalized) or _is_under(resolved):
        raise ProductionPathRefused(f"refusing to touch production path: {path}")


SUBJECT_AAD = "activity_events.subject"
SUBJECT_INDEX_PREFIX = "activity.subject\0"

_FIELD_KEY = os.urandom(32)  # random 32-byte AES key for the scratch DB
_INDEX_KEY = os.urandom(32)  # random 32-byte HMAC key for the scratch DB

_CIPHER = FieldCipher({"k1": _FIELD_KEY}, active_key_id="k1")
_INDEXER = BlindIndexer(_INDEX_KEY)


def _encrypt(subject: str) -> bytes:
    return _CIPHER.encrypt(subject, aad=SUBJECT_AAD)


def _blind(subject: str) -> bytes:
    return _INDEXER.index(SUBJECT_INDEX_PREFIX + subject)


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------

_MIGRATION_THRESHOLD_MS: float = 500.0

# The release root: the directory that holds alembic.ini and migrations/ (this file is in scripts/).
_RELEASE_ROOT = Path(__file__).resolve().parents[1]


def _migrate(db_path: Path) -> None:
    # Run the migration with the running interpreter's own alembic — the release venv's on the VPS,
    # where there is no ``uv`` — from the release root so alembic.ini and migrations/ are found.
    # env.py reads only OGK_DATABASE_PATH, so pass only that: never the ambient env or ogk.env.
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        check=False,
        cwd=_RELEASE_ROOT,
        env={"OGK_DATABASE_PATH": str(db_path)},
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        sys.exit(f"alembic upgrade failed:\n{result.stderr}")


# ---------------------------------------------------------------------------
# Seed
# ---------------------------------------------------------------------------

ISO_FMT = "%Y-%m-%dT%H:%M:%S.%fZ"

# Asia/Ho_Chi_Minh = UTC+7, no DST.
_HCM_OFFSET = dt.timedelta(hours=7)

# 90-day window ending today (exclusive), expressed as UTC strings.
_TODAY_HCM = dt.date(2026, 12, 20)
_END_LOCAL = _TODAY_HCM  # exclusive upper bound (day after last day)
_START_LOCAL = _TODAY_HCM - dt.timedelta(days=90)  # inclusive lower bound

# Convert local-day boundaries to UTC.  Local midnight = UTC midnight - 7 h.
_RANGE_START_UTC = (
    dt.datetime(_START_LOCAL.year, _START_LOCAL.month, _START_LOCAL.day, tzinfo=dt.UTC)
    - _HCM_OFFSET
)
_RANGE_END_UTC = (
    dt.datetime(_END_LOCAL.year, _END_LOCAL.month, _END_LOCAL.day, tzinfo=dt.UTC) - _HCM_OFFSET
)

_RANGE_SECONDS = int((_RANGE_END_UTC - _RANGE_START_UTC).total_seconds())

# 100 distinct application names; 500 distinct registrable domains.
_APPS = [f"app_{i:03d}.exe" for i in range(100)]
_DOMAINS = [f"domain{i:04d}.example.org" for i in range(500)]


@functools.cache
def _pools() -> tuple[list[bytes], list[bytes], list[bytes], list[bytes]]:
    """Blind indexes and ciphertexts for the subject pool, computed once on first use (kept out of
    import so the module can be imported — by the perf test and the unit tests — without work)."""
    return (
        [_blind(a) for a in _APPS],
        [_encrypt(a) for a in _APPS],
        [_blind(d) for d in _DOMAINS],
        [_encrypt(d) for d in _DOMAINS],
    )


_EVENT_TYPES_DISTRIBUTION = [
    # (type, weight, uses_app_pool, has_duration)
    ("app_stop", 35, True, True),
    ("app_start", 20, True, False),
    ("domain_query", 30, False, False),
    ("blocked_app", 8, True, False),
    ("blocked_domain", 7, False, False),
]
_TYPES = [t for t, *_ in _EVENT_TYPES_DISTRIBUTION]
_WEIGHTS = [w for _, w, *_ in _EVENT_TYPES_DISTRIBUTION]
_USES_APP = {t: a for t, _, a, _ in _EVENT_TYPES_DISTRIBUTION}
_HAS_DUR = {t: d for t, _, _, d in _EVENT_TYPES_DISTRIBUTION}


def _random_ts() -> str:
    offset = random.randint(0, _RANGE_SECONDS - 1)  # noqa: S311 - synthetic benchmark data
    ts = _RANGE_START_UTC + dt.timedelta(seconds=offset)
    return ts.strftime(ISO_FMT)


def _make_child_row(child_id: str, device_id: str, policy_id: str) -> tuple:
    etype = random.choices(_TYPES, _WEIGHTS)[0]  # noqa: S311 - synthetic benchmark data
    uses_app = _USES_APP[etype]
    has_dur = _HAS_DUR[etype]
    app_indexes, app_encs, dom_indexes, dom_encs = _pools()
    if uses_app:
        idx = random.randrange(len(_APPS))  # noqa: S311
        s_enc = app_encs[idx]
        s_idx = app_indexes[idx]
    else:
        idx = random.randrange(len(_DOMAINS))  # noqa: S311
        s_enc = dom_encs[idx]
        s_idx = dom_indexes[idx]
    duration = random.randint(60, 3600) if has_dur else 0  # noqa: S311
    return (
        _random_ts(),
        device_id,
        child_id,
        etype,
        s_enc,
        s_idx,
        duration,
        policy_id,
    )


def _make_other_row(child_id: str, device_id: str, policy_id: str) -> tuple:
    etype = random.choice(_TYPES)  # noqa: S311 - synthetic benchmark data
    # Other children: use random bytes — same storage footprint, no AES cost.
    s_enc = os.urandom(random.randint(45, 80))  # noqa: S311
    s_idx = os.urandom(32)
    duration = random.randint(60, 3600) if _HAS_DUR[etype] else 0  # noqa: S311
    return (
        _random_ts(),
        device_id,
        child_id,
        etype,
        s_enc,
        s_idx,
        duration,
        policy_id,
    )


INSERT_SQL = """
INSERT INTO activity_events
    (ts, device_id, child_id, type, subject_enc, subject_index, duration_sec, policy_id)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""

INSERT_USAGE_SQL = """
INSERT INTO device_daily_usage (device_id, local_date, child_id, used_sec, updated_at)
VALUES (?, ?, ?, ?, ?)
"""

_BATCH = 5_000


def _insert_events(conn: sqlite3.Connection, rows: list[tuple]) -> None:
    batch: list[tuple] = []
    for row in rows:
        batch.append(row)
        if len(batch) == _BATCH:
            conn.executemany(INSERT_SQL, batch)
            batch.clear()
    if batch:
        conn.executemany(INSERT_SQL, batch)
    conn.commit()


def _seed_target_child(
    conn: sqlite3.Connection, child_id: str, devices: tuple[str, str], policy: str
) -> None:
    print("Seeding 100 000 events for target child … ", end="", flush=True)
    for dev in devices:
        _insert_events(conn, [_make_child_row(child_id, dev, policy) for _ in range(50_000)])
    print("done")


def _seed_background(conn: sqlite3.Connection, policy: str) -> None:
    print("Seeding 400 000 background events … ", end="", flush=True)
    for _ in range(10):
        other_child, other_dev = str(uuid.uuid4()), str(uuid.uuid4())
        _insert_events(
            conn, [_make_other_row(other_child, other_dev, policy) for _ in range(40_000)]
        )
    print("done")


def _seed_retention(conn: sqlite3.Connection, child_id: str, dev: str, policy: str) -> None:
    """10 000 events older than 90 days: the report must drop their local days as RETENTION."""
    print("Seeding 10 000 RETENTION events (older than 90 days) … ", end="", flush=True)
    rows = []
    for _ in range(10_000):
        row = list(_make_child_row(child_id, dev, policy))
        old = _RANGE_START_UTC - dt.timedelta(days=random.randint(1, 30))  # noqa: S311
        row[0] = old.strftime(ISO_FMT)
        rows.append(tuple(row))
    _insert_events(conn, rows)
    print("done")


def _seed_tombstone(conn: sqlite3.Connection, child_id: str) -> None:
    """A tombstone over a 3-day window inside the range: those local days are DELETED (excluded)."""
    seg_start = _RANGE_START_UTC + dt.timedelta(days=30)
    seg_end = seg_start + dt.timedelta(days=3)
    conn.execute(
        "INSERT INTO deletion_tombstones "
        "(id, deletion_request_id, child_id, range_start, range_end, end_local_date, created_at) "
        "VALUES (?, NULL, ?, ?, ?, ?, ?)",
        (
            str(uuid.uuid4()),
            child_id,
            seg_start.strftime(ISO_FMT),
            seg_end.strftime(ISO_FMT),
            (seg_end + _HCM_OFFSET).date().isoformat(),
            dt.datetime.now(dt.UTC).strftime(ISO_FMT),
        ),
    )
    conn.commit()


def _seed_usage(conn: sqlite3.Connection, child_id: str, devices: tuple[str, str]) -> None:
    now_str = dt.datetime.now(dt.UTC).strftime(ISO_FMT)
    rows = []
    cur = _START_LOCAL
    while cur < _END_LOCAL:
        for dev in devices:
            rows.append((dev, cur.isoformat(), child_id, random.randint(0, 86400), now_str))  # noqa: S311
        cur += dt.timedelta(days=1)
    conn.executemany(INSERT_USAGE_SQL, rows)
    conn.commit()


def _seed(conn: sqlite3.Connection) -> tuple[str, str, str]:
    """Seed ~510 000 events (100k for the target child, 400k background, 10k RETENTION) plus a
    DELETED tombstone and 90 days of usage; return (child_id, device_a, device_b)."""
    child_id, dev_a, dev_b, policy = (str(uuid.uuid4()) for _ in range(4))
    _seed_target_child(conn, child_id, (dev_a, dev_b), policy)
    _seed_background(conn, policy)
    _seed_retention(conn, child_id, dev_a, policy)
    _seed_tombstone(conn, child_id)
    _seed_usage(conn, child_id, (dev_a, dev_b))
    return child_id, dev_a, dev_b


# ---------------------------------------------------------------------------
# Benchmark helpers
# ---------------------------------------------------------------------------

_RANGE_START_STR = _RANGE_START_UTC.strftime(ISO_FMT)
_RANGE_END_STR = _RANGE_END_UTC.strftime(ISO_FMT)
_START_DATE_STR = _START_LOCAL.isoformat()
_END_DATE_STR = (_END_LOCAL - dt.timedelta(days=1)).isoformat()  # inclusive

N_TRIALS = 25


def _percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def _time_query(conn: sqlite3.Connection, sql: str, params: tuple) -> dict[str, float]:
    # Warm up: one un-timed run to populate the page cache.
    conn.execute(sql, params).fetchall()

    times = []
    for _ in range(N_TRIALS):
        t0 = time.perf_counter()
        conn.execute(sql, params).fetchall()
        times.append(time.perf_counter() - t0)

    return {
        "min_ms": min(times) * 1000,
        "p95_ms": _percentile(times, 95) * 1000,
        "max_ms": max(times) * 1000,
    }


def _explain(conn: sqlite3.Connection, label: str, sql: str, params: tuple) -> None:
    rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
    print(f"\n  EXPLAIN QUERY PLAN — {label}")
    for row in rows:
        print(f"    {row}")


# ---------------------------------------------------------------------------
# Queries (exactly as the report service will issue them)
# ---------------------------------------------------------------------------

# Screen-time: device_daily_usage, grouped by week Monday.
# Week Monday for a local_date: subtract (weekday + 6) % 7 days.
_SCREEN_TIME_CHILD = """
SELECT
    date(local_date,
         '-' || ((cast(strftime('%w', local_date) as integer) + 6) % 7) || ' days'
    ) AS week_monday,
    device_id,
    SUM(used_sec) AS total_sec,
    COUNT(*)      AS days_in_range
FROM device_daily_usage
WHERE child_id = ?
  AND local_date >= ?
  AND local_date <= ?
GROUP BY week_monday, device_id
ORDER BY week_monday, device_id
"""

_SCREEN_TIME_DEVICE = """
SELECT
    date(local_date,
         '-' || ((cast(strftime('%w', local_date) as integer) + 6) % 7) || ' days'
    ) AS week_monday,
    device_id,
    SUM(used_sec) AS total_sec,
    COUNT(*)      AS days_in_range
FROM device_daily_usage
WHERE child_id = ?
  AND device_id = ?
  AND local_date >= ?
  AND local_date <= ?
GROUP BY week_monday, device_id
ORDER BY week_monday, device_id
"""

# Top-apps: activity_events, type=app_stop, group by blind index.
_TOP_APPS_CHILD = """
SELECT subject_index, SUM(duration_sec) AS total_sec, COUNT(*) AS launches
FROM activity_events
WHERE child_id = ?
  AND type    = 'app_stop'
  AND ts      >= ?
  AND ts      < ?
GROUP BY subject_index
ORDER BY total_sec DESC
LIMIT 10
"""

_TOP_APPS_DEVICE = """
SELECT subject_index, SUM(duration_sec) AS total_sec, COUNT(*) AS launches
FROM activity_events
WHERE child_id  = ?
  AND device_id = ?
  AND type      = 'app_stop'
  AND ts        >= ?
  AND ts        < ?
GROUP BY subject_index
ORDER BY total_sec DESC
LIMIT 10
"""

# Top-domains: activity_events, type=domain_query, group by blind index.
_TOP_DOMAINS_CHILD = """
SELECT subject_index, COUNT(*) AS queries
FROM activity_events
WHERE child_id = ?
  AND type    = 'domain_query'
  AND ts      >= ?
  AND ts      < ?
GROUP BY subject_index
ORDER BY queries DESC
LIMIT 10
"""

_TOP_DOMAINS_DEVICE = """
SELECT subject_index, COUNT(*) AS queries
FROM activity_events
WHERE child_id  = ?
  AND device_id = ?
  AND type      = 'domain_query'
  AND ts        >= ?
  AND ts        < ?
GROUP BY subject_index
ORDER BY queries DESC
LIMIT 10
"""

# Blocked-counts: activity_events, per local day (UTC+7).
# SQLite datetime() understands the trailing 'Z' as UTC in 3.38+; we use
# replace() for compatibility with older builds.
_BLOCKED_CHILD = """
SELECT
    strftime('%Y-%m-%d', replace(ts, 'Z', ''), '+7 hours') AS local_day,
    SUM(type = 'blocked_app')    AS blocked_apps,
    SUM(type = 'blocked_domain') AS blocked_domains
FROM activity_events
WHERE child_id = ?
  AND type    IN ('blocked_app', 'blocked_domain')
  AND ts      >= ?
  AND ts      < ?
GROUP BY local_day
ORDER BY local_day
"""

_BLOCKED_DEVICE = """
SELECT
    strftime('%Y-%m-%d', replace(ts, 'Z', ''), '+7 hours') AS local_day,
    SUM(type = 'blocked_app')    AS blocked_apps,
    SUM(type = 'blocked_domain') AS blocked_domains
FROM activity_events
WHERE child_id  = ?
  AND device_id = ?
  AND type      IN ('blocked_app', 'blocked_domain')
  AND ts        >= ?
  AND ts        < ?
GROUP BY local_day
ORDER BY local_day
"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def _peak_rss_bytes() -> int:
    maxrss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    # ru_maxrss is the peak RSS: bytes on macOS, kibibytes on Linux (tests/perf/harness semantics).
    return maxrss if sys.platform == "darwin" else maxrss * 1024


def _rss_mb() -> float:
    return _peak_rss_bytes() / (1024 * 1024)


def _print_result(label: str, stats: dict[str, float]) -> None:
    print(
        f"  {label:<42}  "
        f"min={stats['min_ms']:6.1f} ms  "
        f"p95={stats['p95_ms']:6.1f} ms  "
        f"max={stats['max_ms']:6.1f} ms"
    )


P95_LIMIT_MS = 1000.0  # the VPS budget (SC-040): any report p95 over 1 s stops the update

# Keys and range exposed so the perf test (T218) builds the same synthetic database and times the
# real report adapters against it with a cipher/indexer that match the seeded rows.
FIELD_CIPHER = _CIPHER
BLIND_INDEXER = _INDEXER
RANGE_START_UTC = _RANGE_START_UTC
RANGE_END_UTC = _RANGE_END_UTC
START_LOCAL = _START_LOCAL
END_LOCAL = _END_LOCAL


@dataclass(frozen=True)
class Synthetic:
    db_path: Path
    child_id: str
    device_a: str
    device_b: str


@contextlib.contextmanager
def build_synthetic_db() -> Iterator[Synthetic]:
    """Build the 500k-event scratch database in a private mktemp folder and delete it on exit,
    success or failure. Reused by the perf test (T218) and ``main``."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="ogk_bench_"))
    db_path = tmp_dir / "bench.sqlite3"
    _guard(tmp_dir)  # refuse a production path before anything is written to it
    _guard(db_path)
    try:
        _migrate(db_path)
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=OFF")  # seed data only, no app layer
        try:
            child_id, dev_a, dev_b = _seed(conn)
        finally:
            conn.close()
        yield Synthetic(db_path=db_path, child_id=child_id, device_a=dev_a, device_b=dev_b)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> None:
    # Reduce CPU priority immediately.
    with contextlib.suppress(OSError):
        os.nice(19)

    with build_synthetic_db() as syn:
        child_id, dev_a, dev_b = syn.child_id, syn.device_a, syn.device_b
        conn = sqlite3.connect(str(syn.db_path))
        conn.execute("PRAGMA foreign_keys=OFF")

        rss_after_seed = _rss_mb()
        print(f"\nScratch database: {syn.db_path}")
        print(f"RSS after seed: {rss_after_seed:.1f} MiB (peak)\n")

        print(f"Range: {_START_DATE_STR} … {_END_DATE_STR} (Asia/Ho_Chi_Minh)")
        print(f"       UTC {_RANGE_START_STR} … {_RANGE_END_STR}")
        print(f"Target child: {child_id}")
        print(f"Device A:     {dev_a}")
        print(f"Device B:     {dev_b}")
        print(f"Trials per query: {N_TRIALS}\n")

        # --- EXPLAIN QUERY PLAN (once, before timing) ---
        _explain(
            conn,
            "screen-time (child)",
            _SCREEN_TIME_CHILD,
            (child_id, _START_DATE_STR, _END_DATE_STR),
        )
        _explain(
            conn,
            "screen-time (device)",
            _SCREEN_TIME_DEVICE,
            (child_id, dev_a, _START_DATE_STR, _END_DATE_STR),
        )
        _explain(
            conn, "top-apps (child)", _TOP_APPS_CHILD, (child_id, _RANGE_START_STR, _RANGE_END_STR)
        )
        _explain(
            conn,
            "top-apps (device)",
            _TOP_APPS_DEVICE,
            (child_id, dev_a, _RANGE_START_STR, _RANGE_END_STR),
        )
        _explain(
            conn,
            "top-domains (child)",
            _TOP_DOMAINS_CHILD,
            (child_id, _RANGE_START_STR, _RANGE_END_STR),
        )
        _explain(
            conn,
            "top-domains (device)",
            _TOP_DOMAINS_DEVICE,
            (child_id, dev_a, _RANGE_START_STR, _RANGE_END_STR),
        )
        _explain(
            conn,
            "blocked-counts (child)",
            _BLOCKED_CHILD,
            (child_id, _RANGE_START_STR, _RANGE_END_STR),
        )
        _explain(
            conn,
            "blocked-counts (device)",
            _BLOCKED_DEVICE,
            (child_id, dev_a, _RANGE_START_STR, _RANGE_END_STR),
        )

        # --- Timing ---
        print("\n--- Query timings ---")
        queries = [
            (
                "screen-time  (whole child) ",
                _SCREEN_TIME_CHILD,
                (child_id, _START_DATE_STR, _END_DATE_STR),
            ),
            (
                "screen-time  (device A)    ",
                _SCREEN_TIME_DEVICE,
                (child_id, dev_a, _START_DATE_STR, _END_DATE_STR),
            ),
            (
                "top-apps     (whole child) ",
                _TOP_APPS_CHILD,
                (child_id, _RANGE_START_STR, _RANGE_END_STR),
            ),
            (
                "top-apps     (device A)    ",
                _TOP_APPS_DEVICE,
                (child_id, dev_a, _RANGE_START_STR, _RANGE_END_STR),
            ),
            (
                "top-domains  (whole child) ",
                _TOP_DOMAINS_CHILD,
                (child_id, _RANGE_START_STR, _RANGE_END_STR),
            ),
            (
                "top-domains  (device A)    ",
                _TOP_DOMAINS_DEVICE,
                (child_id, dev_a, _RANGE_START_STR, _RANGE_END_STR),
            ),
            (
                "blocked-counts (whole child)",
                _BLOCKED_CHILD,
                (child_id, _RANGE_START_STR, _RANGE_END_STR),
            ),
            (
                "blocked-counts (device A)  ",
                _BLOCKED_DEVICE,
                (child_id, dev_a, _RANGE_START_STR, _RANGE_END_STR),
            ),
        ]
        all_p95 = []
        for label, sql, params in queries:
            stats = _time_query(conn, sql, params)
            all_p95.append(stats["p95_ms"])
            _print_result(label, stats)

        rss_peak = _rss_mb()
        print(f"\nPeak RSS (ru_maxrss): {rss_peak:.1f} MiB")
        worst = max(all_p95)
        # The covering index ix_activity_events_report already exists in migration 0007. A new
        # migration is advisable only if any p95 > 500 ms (the plan's scratch-benchmark rule).
        print("\nMigration needed: ", end="")
        print(
            f"NO — worst p95 is {worst:.1f} ms (threshold {_MIGRATION_THRESHOLD_MS:.0f} ms)"
            if worst < _MIGRATION_THRESHOLD_MS
            else f"YES — worst p95 is {worst:.1f} ms, exceeds {_MIGRATION_THRESHOLD_MS:.0f} ms"
        )
        conn.close()

    # The VPS budget (SC-040): any report p95 over 1 s stops the update (non-zero exit). Raised
    # after the ``with`` block so the scratch folder is already deleted.
    if worst > P95_LIMIT_MS:
        print(f"\nFAIL: worst p95 {worst:.1f} ms exceeds the {P95_LIMIT_MS:.0f} ms VPS budget")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
