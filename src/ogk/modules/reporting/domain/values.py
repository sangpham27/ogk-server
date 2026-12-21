"""Report value objects and read models (tasks T216; US11, FR-068 - FR-071, FR-138, FR-139).

These are the figures a report is made of, independent of their JSON shape (the routers serialize
them to the Contract Pack v1.9.0 schemas). ``DayStatus`` and ``UnavailableReason`` mirror the
``ReportDayStatus`` and ``UnavailableReason`` schemas.
"""

from __future__ import annotations

import datetime as dt
import enum
import uuid
from dataclasses import dataclass


class DayStatus(enum.Enum):
    DATA = "DATA"
    EMPTY = "EMPTY"
    UNAVAILABLE = "UNAVAILABLE"


class UnavailableReason(enum.Enum):
    DELETED = "DELETED"
    RETENTION = "RETENTION"  # wins over DELETED when both apply (FR-138)


@dataclass(frozen=True, slots=True)
class UnavailableDay:
    date: dt.date
    reason: UnavailableReason


@dataclass(frozen=True, slots=True)
class DevicePeriod:
    device_id: uuid.UUID
    used_sec: int
    quota_sec: int | None  # only today's row, and never a weekly row (no quota history)


@dataclass(frozen=True, slots=True)
class ScreenTimeRow:
    bucket_start: dt.date  # the day (daily) or the week's Monday (weekly)
    per_device: list[DevicePeriod]
    sum_of_devices_sec: int
    status: DayStatus
    unavailable_reason: UnavailableReason | None
    days_in_range: int  # 1 for daily rows; 1-7 for weekly rows


@dataclass(frozen=True, slots=True)
class ScreenTimeReport:
    child_id: uuid.UUID
    period: str  # daily | weekly
    from_date: dt.date
    to_date: dt.date
    time_zone: str
    rows: list[ScreenTimeRow]
    notes: list[str]
    unavailable_days: list[UnavailableDay]


@dataclass(frozen=True, slots=True)
class AppItem:
    application: str
    running_time_sec: int
    launches: int


@dataclass(frozen=True, slots=True)
class TopApplicationsReport:
    items: list[AppItem]
    unavailable_days: list[UnavailableDay]


@dataclass(frozen=True, slots=True)
class DomainItem:
    domain: str
    lookups: int


@dataclass(frozen=True, slots=True)
class TopDomainsReport:
    items: list[DomainItem]
    unavailable_days: list[UnavailableDay]


@dataclass(frozen=True, slots=True)
class BlockedRow:
    date: dt.date
    blocked_app_events: int
    blocked_domain_events: int
    status: DayStatus
    unavailable_reason: UnavailableReason | None


@dataclass(frozen=True, slots=True)
class BlockedCountsReport:
    rows: list[BlockedRow]
    totals_blocked_app_events: int
    totals_blocked_domain_events: int
    unavailable_days: list[UnavailableDay]
