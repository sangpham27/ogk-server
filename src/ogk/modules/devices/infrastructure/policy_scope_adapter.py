"""``devices``' adapter for ``policies.DeviceScopeReader`` (tasks T111; R-33).

Built on the ``DeviceDirectory`` (T093) and bound once in ``ogk.bootstrap.PORT_BINDINGS``.
"""

from __future__ import annotations

import uuid

from ogk.modules.devices.infrastructure.directory import SqlDeviceDirectory
from ogk.modules.policies.public import DeviceScope
from ogk.platform.db.uow import UnitOfWork


class DevicePolicyScopeAdapter:
    def __init__(self, directory: SqlDeviceDirectory | None = None) -> None:
        self._directory = directory or SqlDeviceDirectory()

    def device(
        self, uow: UnitOfWork, parent_id: uuid.UUID, device_id: uuid.UUID
    ) -> DeviceScope | None:
        entry = self._directory.device(uow, parent_id, device_id)
        if entry is None:
            return None
        return DeviceScope(
            device_id=entry.device_id,
            parent_id=entry.parent_id,
            child_id=entry.child_id,
            status=entry.status,
            applied_effective_revision=entry.applied_effective_revision,
        )

    def active_devices(
        self, uow: UnitOfWork, parent_id: uuid.UUID, child_id: uuid.UUID
    ) -> list[uuid.UUID]:
        return self._directory.active_devices(uow, parent_id, child_id)
