"""Public interface of the ``devices`` module.

Other modules may import only this module (research R-05, R-33). ``DeviceDirectory`` (T093)
answers, inside the caller's unit of work and scoped to a household: a device's child, status,
command sequence and last applied revision, and a child's ACTIVE devices.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from ogk.modules.devices.infrastructure.directory import DeviceEntry, SqlDeviceDirectory
from ogk.platform.db.uow import UnitOfWork

__all__ = ["DeviceDirectory", "DeviceEntry", "SqlDeviceDirectory"]


class DeviceDirectory(Protocol):
    def device(
        self, uow: UnitOfWork, parent_id: uuid.UUID, device_id: uuid.UUID
    ) -> DeviceEntry | None:
        """The household's device (another household's: None)."""
        ...

    def active_devices(
        self, uow: UnitOfWork, parent_id: uuid.UUID, child_id: uuid.UUID
    ) -> list[uuid.UUID]: ...
