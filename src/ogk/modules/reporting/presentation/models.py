"""Response models for the report routes (tasks T217; Constitution IV, Contract Pack v1.9.0).

Each model mirrors one ``contracts/openapi.yaml`` schema field for field, so FastAPI filters every
body to the contract (no leak) and the ``test_response_models`` gate matches names. ``from`` and
``to`` are reserved words, so they are Python ``from_``/``to`` fields with the contract alias;
responses serialize by alias. ``status`` and ``unavailable_reason`` carry the enum string values.
"""

from __future__ import annotations

import datetime as dt
import uuid

from pydantic import BaseModel, ConfigDict, Field


class UnavailableDay(BaseModel):
    date: dt.date
    reason: str  # UnavailableReason


class ScreenTimePerDevice(BaseModel):
    device_id: uuid.UUID
    used_sec: int
    quota_sec: int | None


class ScreenTimeRow(BaseModel):
    bucket_start: dt.date
    per_device: list[ScreenTimePerDevice]
    sum_of_devices_sec: int
    status: str  # ReportDayStatus
    unavailable_reason: str | None
    days_in_range: int


class ScreenTimeReport(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    child_id: uuid.UUID
    period: str
    from_: dt.date = Field(alias="from")
    to: dt.date
    time_zone: str
    rows: list[ScreenTimeRow]
    notes: list[str]
    unavailable_days: list[UnavailableDay]


class AppItem(BaseModel):
    application: str
    running_time_sec: int
    launches: int


class TopApplicationsReport(BaseModel):
    metric: str
    items: list[AppItem]
    unavailable_days: list[UnavailableDay]


class DomainItem(BaseModel):
    domain: str
    lookups: int


class TopDomainsReport(BaseModel):
    metric: str
    items: list[DomainItem]
    unavailable_days: list[UnavailableDay]


class BlockedRow(BaseModel):
    date: dt.date
    blocked_app_events: int
    blocked_domain_events: int
    status: str  # ReportDayStatus
    unavailable_reason: str | None


class BlockedTotals(BaseModel):
    blocked_app_events: int
    blocked_domain_events: int


class BlockedCountsReport(BaseModel):
    rows: list[BlockedRow]
    totals: BlockedTotals
    unavailable_days: list[UnavailableDay]
