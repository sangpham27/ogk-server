"""Consumer-owned ports of the policies module (research R-33; tasks T110).

- ``DeviceScopeReader``: what ``policies`` needs to know about a device, read inside the caller's
  unit of work: its household, its child and whether it is ACTIVE. ``devices`` implements it on
  top of its ``DeviceDirectory`` (T111), so ``policies`` never imports ``devices``. A publish
  raises the revision only of the devices it reports ACTIVE in the same transaction (R-46).
- ``PolicyChangeNotifier``: called after commit, once per raised device, with the new effective
  revision. The device gateway's ``PolicyPushNotifier`` sends ``policy.updated`` (bound since
  T123); a publish never depends on it (an offline device learns from its heartbeat).
  ``NoPolicyChangeNotifier`` remains for tests. Implementations must not block and must not raise.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

from ogk.platform.db.uow import UnitOfWork

ACTIVE = "ACTIVE"
REMOVED = "REMOVED"


@dataclass(frozen=True, slots=True)
class DeviceScope:
    device_id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    status: str  # ACTIVE | REVOKED | REMOVED
    applied_effective_revision: int | None

    @property
    def active(self) -> bool:
        return self.status == ACTIVE


class DeviceScopeReader(Protocol):
    def device(
        self, uow: UnitOfWork, parent_id: uuid.UUID, device_id: uuid.UUID
    ) -> DeviceScope | None:
        """The household's device, or None (another household's device looks missing)."""
        ...

    def active_devices(
        self, uow: UnitOfWork, parent_id: uuid.UUID, child_id: uuid.UUID
    ) -> list[uuid.UUID]:
        """The child's ACTIVE devices; REVOKED and REMOVED ones are never listed."""
        ...


class PolicyChangeNotifier(Protocol):
    def policy_updated(self, device_id: uuid.UUID, effective_revision: int) -> None: ...


class NoPolicyChangeNotifier:
    def policy_updated(self, device_id: uuid.UUID, effective_revision: int) -> None:  # noqa: ARG002
        return None  # tests that compose without the device gateway
