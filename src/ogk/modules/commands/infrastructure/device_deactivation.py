"""The commands adapter for ``devices.DeviceDeactivationStep`` (T166; FR-119; spec US6.3;
research R-76).

Inside the revoke, removal or refresh-reuse transaction, before commit, every open command of
the device (``PENDING``, ``DELIVERED``, ``ACKNOWLEDGED``) is stored ``EXPIRED`` with
``closed_origin`` ``DEVICE_REVOKED`` or ``DEVICE_REMOVED`` and ``completed_at`` now. Nothing is
pushed (the socket closes with ``4403`` after commit). A revoke that rolls back closes nothing.
"""

from __future__ import annotations

import uuid

from sqlalchemy import update

from ogk.modules.commands.domain.values import (
    CLOSED_BY_REMOVAL,
    CLOSED_BY_REVOKE,
    EXPIRED,
    OPEN_STATUSES,
)
from ogk.modules.commands.infrastructure.models import RemoteCommandRow
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork


class CloseOpenCommands:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def on_deactivation(self, uow: UnitOfWork, device_id: uuid.UUID, origin: str) -> None:
        if origin not in (CLOSED_BY_REVOKE, CLOSED_BY_REMOVAL):
            raise ValueError("unknown deactivation origin")
        uow.session.execute(
            update(RemoteCommandRow)
            .where(
                RemoteCommandRow.device_id == device_id,
                RemoteCommandRow.status.in_(sorted(OPEN_STATUSES)),
            )
            .values(status=EXPIRED, closed_origin=origin, completed_at=self._clock.now())
        )
