"""Serialize report read models to the Contract Pack v1.9.0 JSON shapes (tasks T217; US11).

Plain dicts (not pydantic models) keep the ``from`` field — a Python keyword — straightforward and
make the parent and child-view bodies byte-for-byte identical (SC-041): the same service output
runs through the same serializer, so nothing in the path can diverge by route.
"""

from __future__ import annotations

from typing import Any

from ogk.modules.reporting.domain.values import (
    BlockedCountsReport,
    ScreenTimeReport,
    TopApplicationsReport,
    TopDomainsReport,
    UnavailableDay,
)

APPLICATION_RUNNING_TIME_SEC = "APPLICATION_RUNNING_TIME_SEC"
DNS_LOOKUP_COUNT = "DNS_LOOKUP_COUNT"


def _unavailable_days(days: list[UnavailableDay]) -> list[dict[str, Any]]:
    return [{"date": day.date.isoformat(), "reason": day.reason.value} for day in days]


def screen_time_view(report: ScreenTimeReport) -> dict[str, Any]:
    return {
        "child_id": str(report.child_id),
        "period": report.period,
        "from": report.from_date.isoformat(),
        "to": report.to_date.isoformat(),
        "time_zone": report.time_zone,
        "rows": [
            {
                "bucket_start": row.bucket_start.isoformat(),
                "per_device": [
                    {
                        "device_id": str(device.device_id),
                        "used_sec": device.used_sec,
                        "quota_sec": device.quota_sec,
                    }
                    for device in row.per_device
                ],
                "sum_of_devices_sec": row.sum_of_devices_sec,
                "status": row.status.value,
                "unavailable_reason": (
                    row.unavailable_reason.value if row.unavailable_reason is not None else None
                ),
                "days_in_range": row.days_in_range,
            }
            for row in report.rows
        ],
        "notes": report.notes,
        "unavailable_days": _unavailable_days(report.unavailable_days),
    }


def top_applications_view(report: TopApplicationsReport) -> dict[str, Any]:
    return {
        "metric": APPLICATION_RUNNING_TIME_SEC,
        "items": [
            {
                "application": item.application,
                "running_time_sec": item.running_time_sec,
                "launches": item.launches,
            }
            for item in report.items
        ],
        "unavailable_days": _unavailable_days(report.unavailable_days),
    }


def top_domains_view(report: TopDomainsReport) -> dict[str, Any]:
    return {
        "metric": DNS_LOOKUP_COUNT,
        "items": [{"domain": item.domain, "lookups": item.lookups} for item in report.items],
        "unavailable_days": _unavailable_days(report.unavailable_days),
    }


def blocked_counts_view(report: BlockedCountsReport) -> dict[str, Any]:
    return {
        "rows": [
            {
                "date": row.date.isoformat(),
                "blocked_app_events": row.blocked_app_events,
                "blocked_domain_events": row.blocked_domain_events,
                "status": row.status.value,
                "unavailable_reason": (
                    row.unavailable_reason.value if row.unavailable_reason is not None else None
                ),
            }
            for row in report.rows
        ],
        "totals": {
            "blocked_app_events": report.totals_blocked_app_events,
            "blocked_domain_events": report.totals_blocked_domain_events,
        },
        "unavailable_days": _unavailable_days(report.unavailable_days),
    }
