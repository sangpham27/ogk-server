"""SC-040 (dev-machine budget): every report answers in p95 < 500 ms on the synthetic database
(task T218; FR-068 - FR-071). The VPS threshold of 1 s is checked separately by T462 and T464.

The database is the one ``scripts/bench_reports.py`` builds — 100 000 events for the target child
among ~510 000, 90 local days, a RETENTION tail and a DELETED 3-day segment, with the real
FieldCipher and BlindIndexer. Each report runs through the real ``activity`` and ``devices`` read
adapters: whole-child and device-filtered top applications and domains, the per-local-day blocked
counts with the DELETED days excluded (UNAVAILABLE exclusion), and the weekly screen-time usage.
25 trials each; the p95 and peak RSS go to ``docs/evidence/perf/report_queries.json``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable

import pytest
from scripts import bench_reports

from ogk.modules.activity.public import ActivityReportReader
from ogk.modules.devices.public import weekly_usage
from ogk.platform.db.engine import create_db_engine
from ogk.platform.db.uow import UnitOfWorkFactory
from ogk.shared.domain.value_objects import LocalDate, TimeZone, UtcInstant
from tests.perf.harness import Measurement, rss_bytes, stopwatch

pytestmark = [pytest.mark.perf, pytest.mark.req("SC-040")]

TRIALS = 25
LIMIT_SEC = 0.5
ZONE = TimeZone("Asia/Ho_Chi_Minh")  # bench_reports' synthetic child lives here (UTC+7, no DST)


def _available_windows() -> list[tuple[UtcInstant, UtcInstant]]:
    """The 90 local days as two coalesced UTC windows around the DELETED 3-day segment (days
    30-32), so the aggregates exercise the service's UNAVAILABLE-day exclusion."""
    first = bench_reports.START_LOCAL
    deleted_start = first + dt.timedelta(days=30)
    deleted_end = first + dt.timedelta(days=33)
    before = (
        ZONE.day_bounds(LocalDate(first))[0],
        ZONE.day_bounds(LocalDate(deleted_start - dt.timedelta(days=1)))[1],
    )
    after = (
        ZONE.day_bounds(LocalDate(deleted_end))[0],
        ZONE.day_bounds(LocalDate(bench_reports.END_LOCAL - dt.timedelta(days=1)))[1],
    )
    return [before, after]


def _available_days() -> list[dt.date]:
    first, last = bench_reports.START_LOCAL, bench_reports.END_LOCAL - dt.timedelta(days=1)
    deleted = {first + dt.timedelta(days=30 + n) for n in range(3)}
    days = [first + dt.timedelta(days=n) for n in range((last - first).days + 1)]
    return [day for day in days if day not in deleted]


def test_every_report_answers_within_500_ms_p95() -> None:
    reader = ActivityReportReader(bench_reports.FIELD_CIPHER)
    windows = _available_windows()
    days = _available_days()
    measurement = Measurement(
        "report_queries",
        unit="s",
        clock="wall",
        limit=LIMIT_SEC,
        description="report reads over a 100k-event synthetic child (dev machine, SC-040)",
    )
    with bench_reports.build_synthetic_db() as syn:
        engine = create_db_engine(syn.db_path)
        uow_factory = UnitOfWorkFactory(engine)
        child = uuid.UUID(syn.child_id)
        device = uuid.UUID(syn.device_a)
        first, last = bench_reports.START_LOCAL, bench_reports.END_LOCAL - dt.timedelta(days=1)

        def screen_time(device_id: uuid.UUID | None = None) -> object:
            with uow_factory.read() as uow:
                return weekly_usage(uow, child, first, last, device_id=device_id)

        def top_apps(device_id: uuid.UUID | None = None) -> object:
            with uow_factory.read() as uow:
                return reader.query_top_apps(uow, child, windows, device_id=device_id)

        def top_domains(device_id: uuid.UUID | None = None) -> object:
            with uow_factory.read() as uow:
                return reader.query_top_domains(uow, child, windows, device_id=device_id)

        def blocked_counts(device_id: uuid.UUID | None = None) -> object:
            # One query per available local day: the report's per-day bucketing path.
            with uow_factory.read() as uow:
                return [
                    reader.query_blocked_counts(
                        uow, child, ZONE.day_bounds(LocalDate(day)), device_id=device_id
                    )
                    for day in days
                ]

        scenarios: dict[str, Callable[[], object]] = {
            "screen_time_child": screen_time,
            "top_apps_child": top_apps,
            "top_apps_device": lambda: top_apps(device),
            "top_domains_child": top_domains,
            "top_domains_device": lambda: top_domains(device),
            "blocked_counts_child": blocked_counts,
            "blocked_counts_device": lambda: blocked_counts(device),
        }
        for run in scenarios.values():
            run()  # warm the page cache once, untimed
        for name, run in scenarios.items():
            for _ in range(TRIALS):
                with stopwatch() as elapsed:
                    result = run()
                measurement.record(elapsed(), scenario=name, rss_bytes=rss_bytes())
                assert result is not None
        engine.dispose()

    measurement.write()
    summary = measurement.summary()
    assert summary["n"] == TRIALS * len(scenarios)
    assert summary["p95"] <= LIMIT_SEC, summary
