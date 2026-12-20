"""Port adapters that forward to the five sibling modules' ``public.py`` (tasks T216; US11).

Each adapter is a thin pass-through so the ``ReportQueryService`` stays free of every other
module's internals and the import-linter boundary holds (reporting may use other modules only
through their ``public.py``, research R-05/R-33).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence

from ogk.modules.activity.public import ActivityReportReader, AppRow, BlockedCounts, DomainRow
from ogk.modules.devices.public import (
    DailyUsageEntry,
    active_child_devices,
    child_owns_device,
    weekly_usage,
)
from ogk.modules.households.public import ChildDirectory
from ogk.modules.policies.public import DevicePolicyFacts
from ogk.modules.privacy.public import tombstones_for_child
from ogk.modules.reporting.application.readers import TombstoneRange, Window
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.value_objects import OwnerScope, TimeZone


class HouseholdTimeZones:
    def __init__(self, children: ChildDirectory) -> None:
        self._children = children

    def time_zone(self, uow: UnitOfWork, scope: OwnerScope, child_id: uuid.UUID) -> TimeZone:
        return self._children.time_zone_for_child(uow, scope, child_id)


class PrivacyTombstones:
    def ranges(self, uow: UnitOfWork, child_id: uuid.UUID) -> list[TombstoneRange]:
        return tombstones_for_child(uow, child_id)


class DeviceUsage:
    def weekly_usage(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        first: dt.date,
        last: dt.date,
        *,
        device_id: uuid.UUID | None = None,
    ) -> list[DailyUsageEntry]:
        return weekly_usage(uow, child_id, first, last, device_id=device_id)


class ActivityAggregates:
    def __init__(self, reader: ActivityReportReader) -> None:
        self._reader = reader

    def top_apps(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        windows: Sequence[Window],
        *,
        device_id: uuid.UUID | None = None,
    ) -> list[AppRow]:
        return self._reader.query_top_apps(uow, child_id, windows, device_id=device_id)

    def top_domains(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        windows: Sequence[Window],
        *,
        device_id: uuid.UUID | None = None,
    ) -> list[DomainRow]:
        return self._reader.query_top_domains(uow, child_id, windows, device_id=device_id)

    def blocked_counts(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        window: Window,
        *,
        device_id: uuid.UUID | None = None,
    ) -> BlockedCounts:
        return self._reader.query_blocked_counts(uow, child_id, window, device_id=device_id)


class PolicyQuotas:
    def __init__(self, facts: DevicePolicyFacts) -> None:
        self._facts = facts

    def quota_sec_today(
        self,
        uow: UnitOfWork,
        *,
        device_id: uuid.UUID,
        child_id: uuid.UUID,
        local_date: dt.date,
    ) -> int | None:
        return self._facts.screen_time_quota_today(
            uow, device_id=device_id, child_id=child_id, local_date=local_date
        )


class DeviceMembership:
    def owns(self, uow: UnitOfWork, child_id: uuid.UUID, device_id: uuid.UUID) -> bool:
        return child_owns_device(uow, child_id, device_id)

    def active(self, uow: UnitOfWork, child_id: uuid.UUID) -> list[uuid.UUID]:
        return active_child_devices(uow, child_id)
