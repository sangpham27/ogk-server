"""The commands table's part of the device purge (FR-021a, FR-078; T167; research R-78).

``purge_removed_devices`` calls ``erase`` for a due device, inside its transaction and before
the device row: the device's commands are deleted explicitly, never by the foreign-key cascade.
They are covered by the 90-day promise, so they never hold a purge back.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

import sqlalchemy as sa

from ogk.modules.commands.infrastructure.models import RemoteCommandRow
from ogk.platform.db.uow import UnitOfWork


class CommandsDeviceEraser:
    @property
    def tables(self) -> tuple[str, ...]:
        return (RemoteCommandRow.__tablename__,)

    def erase(self, uow: UnitOfWork, device_id: uuid.UUID) -> Mapping[str, int]:
        result = uow.session.execute(
            sa.delete(RemoteCommandRow).where(RemoteCommandRow.device_id == device_id)
        )
        return {RemoteCommandRow.__tablename__: int(result.rowcount)}  # type: ignore[attr-defined]
