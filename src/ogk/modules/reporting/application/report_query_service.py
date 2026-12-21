"""The one code path behind every report (tasks T216; US11, FR-068 - FR-071, FR-138, FR-139).

Parent and child routes call the same service with the same arguments, so their JSON is
byte-for-byte identical (SC-041). The service classifies each local day (DayStatusEvaluator),
reads only the available days through the ports, buckets DST-correctly with
``TimeZone.day_bounds``, and leaves every unavailable day contributing zero. It writes nothing.
"""

from __future__ import annotations

import datetime as dt
import uuid

from ogk.modules.reporting.application.day_status import DayStatusEvaluator
from ogk.modules.reporting.application.readers import (
    ActivityReader,
    DeviceReader,
    QuotaReader,
    TimeZoneReader,
    TombstoneReader,
    UsageReader,
    Window,
)
from ogk.modules.reporting.domain.values import (
    AppItem,
    BlockedCountsReport,
    BlockedRow,
    DayStatus,
    DevicePeriod,
    DomainItem,
    ScreenTimeReport,
    ScreenTimeRow,
    TopApplicationsReport,
    TopDomainsReport,
    UnavailableDay,
    UnavailableReason,
)
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import InvalidValue, NotFound
from ogk.shared.domain.value_objects import LocalDate, OwnerScope, TimeZone

MAX_RANGE_DAYS = 92  # inclusive of both endpoints (FR-069)
SCREEN_TIME_NOTES = ["SUM_COUNTS_SIMULTANEOUS_USE_TWICE"]


def _days(first: dt.date, last: dt.date) -> list[dt.date]:
    return [first + dt.timedelta(days=offset) for offset in range((last - first).days + 1)]


def _week_monday(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


class _Classified:
    """One pass over the range: each day's UNAVAILABLE reason (or None), and the windows of the
    maximal runs of available days (coalesced so activity reads use few range predicates)."""

    def __init__(
        self, evaluator: DayStatusEvaluator, zone: TimeZone, first: dt.date, last: dt.date
    ) -> None:
        self.first = first
        self.last = last
        days = _days(first, last)
        self.reasons: dict[dt.date, UnavailableReason | None] = {
            day: evaluator.reason(day) for day in days
        }
        self.available: list[dt.date] = [day for day in days if self.reasons[day] is None]
        self.windows: list[Window] = _coalesce(zone, self.available)

    def unavailable_days(self) -> list[UnavailableDay]:
        return [
            UnavailableDay(day, reason)
            for day, reason in self.reasons.items()
            if reason is not None
        ]


def _run_window(zone: TimeZone, first: dt.date, last: dt.date) -> Window:
    return zone.day_bounds(LocalDate(first))[0], zone.day_bounds(LocalDate(last))[1]


def _coalesce(zone: TimeZone, available: list[dt.date]) -> list[Window]:
    """Merge consecutive available days into maximal runs, each one UTC window (half-open), so
    activity aggregates over a handful of ranges rather than up to 92."""
    windows: list[Window] = []
    runs: list[list[dt.date]] = []
    for day in available:
        if runs and day == runs[-1][-1] + dt.timedelta(days=1):
            runs[-1].append(day)
        else:
            runs.append([day])
    for run in runs:
        windows.append(_run_window(zone, run[0], run[-1]))
    return windows


class ReportQueryService:
    def __init__(
        self,
        *,
        time_zones: TimeZoneReader,
        tombstones: TombstoneReader,
        usage: UsageReader,
        activity: ActivityReader,
        quotas: QuotaReader,
        devices: DeviceReader,
        clock: Clock,
    ) -> None:
        self._time_zones = time_zones
        self._tombstones = tombstones
        self._usage = usage
        self._activity = activity
        self._quotas = quotas
        self._devices = devices
        self._clock = clock

    # -- shared preamble -------------------------------------------------------------------
    def _prepare(  # noqa: PLR0917 - a report's full argument set
        self,
        uow: UnitOfWork,
        scope: OwnerScope,
        child_id: uuid.UUID,
        first: dt.date | None,
        last: dt.date | None,
        device_id: uuid.UUID | None,
    ) -> tuple[TimeZone, dt.date, _Classified]:
        # Ownership and existence are decided before any value validation (NFR-004): another
        # household's child, a deleted child, or a foreign device filter is 404 even when the
        # range is missing or malformed, so a report never reveals a child or device exists.
        zone = self._time_zones.time_zone(uow, scope, child_id)  # NotFound hides existence
        if device_id is not None and not self._devices.owns(uow, child_id, device_id):
            raise NotFound()
        if first is None:
            raise InvalidValue("from", "REQUIRED")
        if last is None:
            raise InvalidValue("to", "REQUIRED")
        if last < first:
            raise InvalidValue("to", "END_BEFORE_START")
        if (last - first).days + 1 > MAX_RANGE_DAYS:  # both endpoints inclusive (FR-069)
            raise InvalidValue("to", "RANGE_TOO_LONG")
        today = self._clock.now().astimezone(zone.zone).date()
        evaluator = DayStatusEvaluator(zone, today, self._tombstones.ranges(uow, child_id))
        return zone, today, _Classified(evaluator, zone, first, last)

    # -- screen time -----------------------------------------------------------------------
    def screen_time(
        self,
        uow: UnitOfWork,
        scope: OwnerScope,
        child_id: uuid.UUID,
        *,
        period: str | None,
        first: dt.date | None,
        last: dt.date | None,
        device_id: uuid.UUID | None = None,
    ) -> ScreenTimeReport:
        zone, today, classified = self._prepare(uow, scope, child_id, first, last, device_id)
        if period not in ("daily", "weekly"):  # validated after ownership (NFR-004)
            raise InvalidValue("period", "REQUIRED")
        usage = self._usage.weekly_usage(
            uow, child_id, classified.first, classified.last, device_id=device_id
        )
        by_day: dict[dt.date, list[tuple[uuid.UUID, int]]] = {}
        for entry in usage:
            if classified.reasons.get(entry.local_date) is None:  # available days only
                by_day.setdefault(entry.local_date, []).append((entry.device_id, entry.used_sec))
        if period == "daily":
            rows = self._daily_rows(uow, child_id, classified, by_day, today)
        else:
            rows = self._weekly_rows(classified, by_day, classified.first, classified.last)
        return ScreenTimeReport(
            child_id=child_id,
            period=period,
            from_date=classified.first,
            to_date=classified.last,
            time_zone=zone.name,
            rows=rows,
            notes=list(SCREEN_TIME_NOTES),
            unavailable_days=classified.unavailable_days(),
        )

    def _device_periods(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        day: dt.date,
        today: dt.date,
        devices: list[tuple[uuid.UUID, int]],
    ) -> list[DevicePeriod]:
        periods = []
        for device_id, used_sec in sorted(devices):
            quota = (
                self._quotas.quota_sec_today(
                    uow, device_id=device_id, child_id=child_id, local_date=day
                )
                if day == today
                else None
            )
            periods.append(DevicePeriod(device_id=device_id, used_sec=used_sec, quota_sec=quota))
        return periods

    def _daily_rows(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        classified: _Classified,
        by_day: dict[dt.date, list[tuple[uuid.UUID, int]]],
        today: dt.date,
    ) -> list[ScreenTimeRow]:
        rows = []
        for day, reason in classified.reasons.items():
            if reason is not None:
                rows.append(
                    ScreenTimeRow(day, [], 0, DayStatus.UNAVAILABLE, reason, days_in_range=1)
                )
                continue
            periods = self._device_periods(uow, child_id, day, today, by_day.get(day, []))
            total = sum(p.used_sec for p in periods)
            status = DayStatus.DATA if total > 0 else DayStatus.EMPTY
            rows.append(ScreenTimeRow(day, periods, total, status, None, days_in_range=1))
        return rows

    def _weekly_rows(
        self,
        classified: _Classified,
        by_day: dict[dt.date, list[tuple[uuid.UUID, int]]],
        first: dt.date,
        last: dt.date,
    ) -> list[ScreenTimeRow]:
        weeks: dict[dt.date, list[dt.date]] = {}
        for day in _days(first, last):
            weeks.setdefault(_week_monday(day), []).append(day)
        rows = []
        for monday in sorted(weeks):
            in_range = weeks[monday]
            reasons = [classified.reasons[day] for day in in_range]
            if all(reason is not None for reason in reasons):
                wins = (
                    UnavailableReason.RETENTION
                    if UnavailableReason.RETENTION in reasons
                    else UnavailableReason.DELETED
                )
                rows.append(
                    ScreenTimeRow(
                        monday, [], 0, DayStatus.UNAVAILABLE, wins, days_in_range=len(in_range)
                    )
                )
                continue
            totals: dict[uuid.UUID, int] = {}
            for day in in_range:
                if classified.reasons[day] is None:
                    for device_id, used_sec in by_day.get(day, []):
                        totals[device_id] = totals.get(device_id, 0) + used_sec
            periods = [
                DevicePeriod(device_id=device_id, used_sec=used_sec, quota_sec=None)
                for device_id, used_sec in sorted(totals.items())
            ]
            summed = sum(totals.values())
            status = DayStatus.DATA if summed > 0 else DayStatus.EMPTY
            rows.append(
                ScreenTimeRow(monday, periods, summed, status, None, days_in_range=len(in_range))
            )
        return rows

    # -- top applications / domains --------------------------------------------------------
    def top_applications(
        self,
        uow: UnitOfWork,
        scope: OwnerScope,
        child_id: uuid.UUID,
        *,
        first: dt.date | None,
        last: dt.date | None,
        device_id: uuid.UUID | None = None,
    ) -> TopApplicationsReport:
        _zone, _today, classified = self._prepare(uow, scope, child_id, first, last, device_id)
        rows = self._activity.top_apps(uow, child_id, classified.windows, device_id=device_id)
        items = [
            AppItem(
                application=r.application, running_time_sec=r.running_time_sec, launches=r.launches
            )
            for r in rows
        ]
        return TopApplicationsReport(items=items, unavailable_days=classified.unavailable_days())

    def top_domains(
        self,
        uow: UnitOfWork,
        scope: OwnerScope,
        child_id: uuid.UUID,
        *,
        first: dt.date | None,
        last: dt.date | None,
        device_id: uuid.UUID | None = None,
    ) -> TopDomainsReport:
        _zone, _today, classified = self._prepare(uow, scope, child_id, first, last, device_id)
        rows = self._activity.top_domains(uow, child_id, classified.windows, device_id=device_id)
        items = [DomainItem(domain=row.domain, lookups=row.lookups) for row in rows]
        return TopDomainsReport(items=items, unavailable_days=classified.unavailable_days())

    # -- blocked counts --------------------------------------------------------------------
    def blocked_counts(
        self,
        uow: UnitOfWork,
        scope: OwnerScope,
        child_id: uuid.UUID,
        *,
        first: dt.date | None,
        last: dt.date | None,
        device_id: uuid.UUID | None = None,
    ) -> BlockedCountsReport:
        zone, _today, classified = self._prepare(uow, scope, child_id, first, last, device_id)
        rows = []
        total_app = total_domain = 0
        for day, reason in classified.reasons.items():
            if reason is not None:
                rows.append(BlockedRow(day, 0, 0, DayStatus.UNAVAILABLE, reason))
                continue
            counts = self._activity.blocked_counts(
                uow, child_id, zone.day_bounds(LocalDate(day)), device_id=device_id
            )
            total = counts.blocked_app_events + counts.blocked_domain_events
            status = DayStatus.DATA if total > 0 else DayStatus.EMPTY
            total_app += counts.blocked_app_events
            total_domain += counts.blocked_domain_events
            rows.append(
                BlockedRow(
                    day,
                    counts.blocked_app_events,
                    counts.blocked_domain_events,
                    status,
                    None,
                )
            )
        return BlockedCountsReport(
            rows=rows,
            totals_blocked_app_events=total_app,
            totals_blocked_domain_events=total_domain,
            unavailable_days=classified.unavailable_days(),
        )
