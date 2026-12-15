"""``CloseOpenInstructions``: privacy's ``devices.DeviceDeactivationStep`` (task T192; FR-081;
research R-91, R-76).

Inside the transaction that moves a device out of ``ACTIVE`` (parent revoke, parent removal,
refresh-reuse revocation), the device's open deletion instructions become ``UNCONFIRMABLE`` with
``closed_at``: a device that can no longer connect never confirms, so the parent sees it at once.
A revoke that rolls back closes nothing.
"""

from __future__ import annotations

import uuid

from ogk.modules.privacy.infrastructure.repositories import SqlDeletionRepository
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork


class CloseOpenInstructions:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def on_deactivation(
        self,
        uow: UnitOfWork,
        device_id: uuid.UUID,
        origin: str,  # noqa: ARG002 - every deactivation closes them
    ) -> None:
        SqlDeletionRepository(uow.session).close_open(device_id, self._clock.now())
