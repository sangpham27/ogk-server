"""The activity tables' answer to the device purge (FR-021a; T146; research R-68).

``purge_removed_devices`` deletes a device only when every bound ``DeviceReferenceChecker``
reports no rows, so the foreign-key cascade never deletes events early. Until T361 makes the
purge delete a due device's events and sync records itself, a device with any of them waits.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa

from ogk.platform.db.types import UuidText
from ogk.platform.db.uow import UnitOfWork

_TABLES = ("activity_events", "event_sync_records")


class ActivityDeviceReferences:
    @property
    def tables(self) -> tuple[str, ...]:
        return _TABLES

    def has_references(self, uow: UnitOfWork, device_id: uuid.UUID) -> bool:
        session = uow.session
        for name in _TABLES:
            table = sa.table(name, sa.column("device_id", UuidText(length=36)))
            query = (
                sa.select(sa.literal(1)).select_from(table).where(table.c.device_id == device_id)
            )
            if session.execute(query.limit(1)).first() is not None:
                return True
        return False
