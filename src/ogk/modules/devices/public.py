"""Public interface of the ``devices`` module.

Other modules may import only this module (research R-05, R-33). ``DeviceDirectory`` (T093)
answers, inside the caller's unit of work and scoped to a household: a device's child, status,
command sequence and last applied revision, and a child's ACTIVE devices.
``RecordHeartbeatState`` (T115) validates a heartbeat and records its status and usage inside the
device gateway's unit of work (T116). ``allocate_command_seq`` (T372) gives commands the device's
next sequence number inside the issuing transaction. ``child_has_device`` (T393) tells the audit
module's policy-history filter whether a device, in any status, is the child's.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from ogk.modules.devices.application.record_heartbeat import (
    HeartbeatState,
    RecordedHeartbeat,
    RecordHeartbeatState,
    UsageReport,
)
from ogk.modules.devices.infrastructure.directory import (
    DeviceEntry,
    SqlDeviceDirectory,
    allocate_command_seq,
    child_devices,
    child_has_device,
)
from ogk.modules.devices.infrastructure.usage import delete_child_usage
from ogk.platform.db.uow import UnitOfWork

__all__ = [
    "DeviceDirectory",
    "DeviceEntry",
    "HeartbeatState",
    "RecordHeartbeatState",
    "RecordedHeartbeat",
    "SqlDeviceDirectory",
    "UsageReport",
    "allocate_command_seq",
    "child_devices",
    "child_has_device",
    "delete_child_usage",
]


class DeviceDirectory(Protocol):
    def device(
        self, uow: UnitOfWork, parent_id: uuid.UUID, device_id: uuid.UUID
    ) -> DeviceEntry | None:
        """The household's device (another household's: None)."""
        ...

    def active_devices(
        self, uow: UnitOfWork, parent_id: uuid.UUID, child_id: uuid.UUID
    ) -> list[uuid.UUID]: ...
