"""The activity tables' part of the device purge (FR-021a; T146, T361; research R-68).

``purge_removed_devices`` calls ``erase`` for a due device, inside its transaction and before
the device row: the device's events and sync records are deleted explicitly, never by the
foreign-key cascade. They are covered by the 90-day promise, so they never hold a purge back.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

import sqlalchemy as sa

from ogk.platform.db.types import UuidText
from ogk.platform.db.uow import UnitOfWork

# Sync records first: an accepted record's activity_event_id would otherwise be set to NULL.
_TABLES = ("event_sync_records", "activity_events")


class ActivityDeviceEraser:
    @property
    def tables(self) -> tuple[str, ...]:
        return _TABLES

    def erase(self, uow: UnitOfWork, device_id: uuid.UUID) -> Mapping[str, int]:
        deleted: dict[str, int] = {}
        for name in _TABLES:
            table = sa.table(name, sa.column("device_id", UuidText(length=36)))
            result = uow.session.execute(sa.delete(table).where(table.c.device_id == device_id))
            deleted[name] = int(result.rowcount)  # type: ignore[attr-defined]
        return deleted
