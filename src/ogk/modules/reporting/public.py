"""Public interface of the ``reporting`` module.

Other modules may import only this module (research R-05, R-33). ``build_report_query_service``
assembles the one read service behind every report route from the sibling-module readers; the
bootstrap passes the already-built ``ChildDirectory``, ``ActivityReportReader`` and
``DevicePolicyFacts`` so reporting never constructs another module's internals.
"""

from __future__ import annotations

from ogk.modules.activity.public import ActivityReportReader
from ogk.modules.households.public import ChildDirectory
from ogk.modules.policies.public import DevicePolicyFacts
from ogk.modules.reporting.application.report_query_service import ReportQueryService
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
from ogk.modules.reporting.infrastructure.adapters import (
    ActivityAggregates,
    DeviceMembership,
    DeviceUsage,
    HouseholdTimeZones,
    PolicyQuotas,
    PrivacyTombstones,
)
from ogk.platform.clock import Clock

__all__ = [
    "AppItem",
    "BlockedCountsReport",
    "BlockedRow",
    "DayStatus",
    "DevicePeriod",
    "DomainItem",
    "ReportQueryService",
    "ScreenTimeReport",
    "ScreenTimeRow",
    "TopApplicationsReport",
    "TopDomainsReport",
    "UnavailableDay",
    "UnavailableReason",
    "build_report_query_service",
]


def build_report_query_service(
    *,
    children: ChildDirectory,
    activity_reader: ActivityReportReader,
    policy_facts: DevicePolicyFacts,
    clock: Clock,
) -> ReportQueryService:
    return ReportQueryService(
        time_zones=HouseholdTimeZones(children),
        tombstones=PrivacyTombstones(),
        usage=DeviceUsage(),
        activity=ActivityAggregates(activity_reader),
        quotas=PolicyQuotas(policy_facts),
        devices=DeviceMembership(),
        clock=clock,
    )
