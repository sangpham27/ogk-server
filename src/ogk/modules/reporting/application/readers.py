"""Reader interfaces the ``ReportQueryService`` is constructed with (tasks T216; US11, R-05/R-33).

These are the service's own collaborator Protocols, injected by ``build_report_query_service`` (the
same pattern ``child_requests`` uses for ``households.ChildDirectory``), not dependency-inversion
seams — reporting is a top-of-stack consumer, so this is deliberately not ``application/ports.py``
(reserved for ports bound once in ``bootstrap.PORT_BINDINGS``). Each reader is implemented in
``reporting/infrastructure`` by forwarding to one sibling module's ``public.py``, so the service
never touches another module's tables; tests bind fakes to these Protocols.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Protocol

from ogk.modules.activity.public import AppRow, BlockedCounts, DomainRow
from ogk.modules.devices.public import DailyUsageEntry
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.value_objects import OwnerScope, TimeZone, UtcInstant

Window = tuple[UtcInstant, UtcInstant]
TombstoneRange = tuple[dt.datetime | None, dt.datetime]


class TimeZoneReader(Protocol):
    def time_zone(self, uow: UnitOfWork, scope: OwnerScope, child_id: uuid.UUID) -> TimeZone:
        """The child's zone; NotFound if the scope does not own the child (hides existence)."""
        ...


class TombstoneReader(Protocol):
    def ranges(self, uow: UnitOfWork, child_id: uuid.UUID) -> list[TombstoneRange]: ...


class UsageReader(Protocol):
    def weekly_usage(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        first: dt.date,
        last: dt.date,
        *,
        device_id: uuid.UUID | None = None,
    ) -> list[DailyUsageEntry]: ...


class ActivityReader(Protocol):
    def top_apps(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        windows: Sequence[Window],
        *,
        device_id: uuid.UUID | None = None,
    ) -> list[AppRow]: ...

    def top_domains(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        windows: Sequence[Window],
        *,
        device_id: uuid.UUID | None = None,
    ) -> list[DomainRow]: ...

    def blocked_counts(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        window: Window,
        *,
        device_id: uuid.UUID | None = None,
    ) -> BlockedCounts: ...


class QuotaReader(Protocol):
    def quota_sec_today(
        self,
        uow: UnitOfWork,
        *,
        device_id: uuid.UUID,
        child_id: uuid.UUID,
        local_date: dt.date,
    ) -> int | None: ...


class DeviceReader(Protocol):
    def owns(self, uow: UnitOfWork, child_id: uuid.UUID, device_id: uuid.UUID) -> bool: ...

    def active(self, uow: UnitOfWork, child_id: uuid.UUID) -> list[uuid.UUID]: ...
