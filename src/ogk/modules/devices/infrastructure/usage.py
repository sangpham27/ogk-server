"""SQL adapter for ``DeviceUsageRepository`` (tasks T115; R-25, R-45; data-model.md
``device_status``, ``device_daily_usage``).

Usage is max-merged in one statement per entry:
``ON CONFLICT(device_id, local_date) DO UPDATE SET used_sec = max(used_sec, excluded.used_sec)``,
so repeated, lower or reordered reports never lower a stored value.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, select, tuple_, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from ogk.modules.devices.infrastructure.models import DeviceDailyUsageRow, DeviceStatusRow
from ogk.platform.db.uow import UnitOfWork


class SqlDeviceUsageRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def report_status(
        self,
        device_id: uuid.UUID,
        *,
        reported_state: str,
        applied_effective_revision: int,
        at: dt.datetime,
    ) -> None:
        self._session.execute(
            update(DeviceStatusRow)
            .where(DeviceStatusRow.device_id == device_id)
            .values(
                last_heartbeat_at=at,
                reported_state=reported_state,
                applied_effective_revision=applied_effective_revision,
            )
            .execution_options(synchronize_session=False)
        )

    def merge_usage(
        self,
        device_id: uuid.UUID,
        child_id: uuid.UUID,
        entries: list[tuple[dt.date, int]],
        now: dt.datetime,
    ) -> None:
        for local_date, used_sec in entries:
            statement = insert(DeviceDailyUsageRow).values(
                device_id=device_id,
                local_date=local_date,
                child_id=child_id,
                used_sec=used_sec,
                updated_at=now,
            )
            self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=[DeviceDailyUsageRow.device_id, DeviceDailyUsageRow.local_date],
                    set_={
                        "used_sec": func.max(
                            DeviceDailyUsageRow.used_sec, statement.excluded.used_sec
                        ),
                        "updated_at": now,
                    },
                )
            )

    def delete_usage(self, device_id: uuid.UUID) -> int:
        result = self._session.execute(
            delete(DeviceDailyUsageRow).where(DeviceDailyUsageRow.device_id == device_id)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    def used_on(self, device_id: uuid.UUID, local_date: dt.date) -> int | None:
        value = self._session.scalar(
            select(DeviceDailyUsageRow.used_sec).where(
                DeviceDailyUsageRow.device_id == device_id,
                DeviceDailyUsageRow.local_date == local_date,
            )
        )
        return None if value is None else int(value)


@dataclass(frozen=True, slots=True)
class DailyUsageEntry:
    device_id: uuid.UUID
    local_date: dt.date
    used_sec: int


def weekly_usage(
    uow: UnitOfWork,
    child_id: uuid.UUID,
    first: dt.date,
    last: dt.date,
    *,
    device_id: uuid.UUID | None = None,
) -> list[DailyUsageEntry]:
    """The child's ``device_daily_usage`` rows with ``first <= local_date <= last`` (both
    inclusive), for the screen-time report (T455; FR-068). Optionally one device only. Read-only;
    ordered by local date then device id for a stable report."""
    query = (
        select(
            DeviceDailyUsageRow.device_id,
            DeviceDailyUsageRow.local_date,
            DeviceDailyUsageRow.used_sec,
        )
        .where(
            DeviceDailyUsageRow.child_id == child_id,
            DeviceDailyUsageRow.local_date >= first,
            DeviceDailyUsageRow.local_date <= last,
        )
        .order_by(DeviceDailyUsageRow.local_date, DeviceDailyUsageRow.device_id)
    )
    if device_id is not None:
        query = query.where(DeviceDailyUsageRow.device_id == device_id)
    return [
        DailyUsageEntry(device_id=did, local_date=day, used_sec=int(used))
        for did, day, used in uow.session.execute(query).all()
    ]


def delete_usage_before(uow: UnitOfWork, before: dt.date, limit: int) -> int:
    """Delete at most ``limit`` daily usage rows with ``local_date < before``, for
    ``retention_activity`` (T190; FR-078; research R-95). Returns how many were deleted."""
    rows = (
        select(DeviceDailyUsageRow.device_id, DeviceDailyUsageRow.local_date)
        .where(DeviceDailyUsageRow.local_date < before)
        .limit(limit)
    )
    key = tuple_(DeviceDailyUsageRow.device_id, DeviceDailyUsageRow.local_date)
    result = uow.session.execute(delete(DeviceDailyUsageRow).where(key.in_(rows)))
    return int(result.rowcount)  # type: ignore[attr-defined]


def delete_child_usage(
    uow: UnitOfWork,
    child_id: uuid.UUID,
    first: dt.date | None,
    last: dt.date,
    limit: int,
) -> int:
    """Delete at most ``limit`` of the child's daily usage rows with ``first <= local_date <=
    last`` (no ``first``: from the beginning), for a privacy deletion (T412, research R-89)."""
    rows = select(DeviceDailyUsageRow.device_id, DeviceDailyUsageRow.local_date).where(
        DeviceDailyUsageRow.child_id == child_id, DeviceDailyUsageRow.local_date <= last
    )
    if first is not None:
        rows = rows.where(DeviceDailyUsageRow.local_date >= first)
    key = tuple_(DeviceDailyUsageRow.device_id, DeviceDailyUsageRow.local_date)
    result = uow.session.execute(delete(DeviceDailyUsageRow).where(key.in_(rows.limit(limit))))
    return int(result.rowcount)  # type: ignore[attr-defined]
