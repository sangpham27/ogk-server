"""Consumer-owned ports called after a device is revoked or removed (T093; research R-33, D1).

Both are called once the transaction has committed, each exactly once with the device id, and
never after a rollback. Their adapters belong to the consuming modules:

- ``DeviceConnectionTerminator``: the device gateway closes the device's WebSocket with 4403
  and drops every later message to it (``device_gateway.SocketTerminator``, bound since User
  Story 3, T122). ``NoConnectionTerminator`` remains for tests that compose without sockets.
- ``DeviceLifecycleListener``: commands end their open commands (T166) and privacy marks open
  deletion instructions unconfirmable (T192). Until then, ``NoLifecycleListener`` is bound.

Implementations must not block and must not raise; a failure is logged by the dispatcher.

``DeviceDeactivationStep`` (US6, T380; research R-76) is called instead *inside* the
transaction that moves a device out of ``ACTIVE`` (parent revoke, parent removal, refresh-reuse
revocation), before commit, with origin ``DEVICE_REVOKED`` or ``DEVICE_REMOVED``: commands
closes the device's open commands there (T166), so a revoke that rolls back closes nothing. It
may write, and a failure rolls the whole revoke back. ``NoDeactivationStep`` does nothing.

``DeviceReferenceChecker`` is asked by the purge instead (``purge_removed_devices``, FR-021a):
inside the purge's transaction, whether the module still holds rows about the device; the purge
waits while any does. Commands, privacy and child requests bind theirs with T236.

``DeviceDataEraser`` is called by the purge once a due device passed every check, in the same
transaction and before the device row: the module deletes its rows about the device. Activity
binds one for events and sync records (T361, research R-68), so they never hold a purge back.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Protocol

from ogk.platform.db.uow import UnitOfWork


class DeviceConnectionTerminator(Protocol):
    def terminate(self, device_id: uuid.UUID) -> None: ...


class DeviceLifecycleListener(Protocol):
    def device_deactivated(self, device_id: uuid.UUID) -> None: ...


class DeviceDeactivationStep(Protocol):
    def on_deactivation(self, uow: UnitOfWork, device_id: uuid.UUID, origin: str) -> None: ...


class DeviceReferenceChecker(Protocol):
    @property
    def tables(self) -> tuple[str, ...]:
        """The tables with a foreign key to ``devices`` that this checker answers for; the purge
        safety test fails for any such table neither the purge nor a bound checker covers."""
        ...

    def has_references(self, uow: UnitOfWork, device_id: uuid.UUID) -> bool: ...


class DeviceDataEraser(Protocol):
    @property
    def tables(self) -> tuple[str, ...]:
        """The tables with a foreign key to ``devices`` whose rows this eraser deletes."""
        ...

    def erase(self, uow: UnitOfWork, device_id: uuid.UUID) -> Mapping[str, int]:
        """Delete the device's rows inside the purge's transaction; deleted rows per table."""
        ...


class NoConnectionTerminator:
    def terminate(self, device_id: uuid.UUID) -> None:  # noqa: ARG002 - no sockets before US3
        return None


class NoDeactivationStep:
    def on_deactivation(
        self,
        uow: UnitOfWork,  # noqa: ARG002 - nothing to close
        device_id: uuid.UUID,  # noqa: ARG002 - nothing to close
        origin: str,  # noqa: ARG002 - nothing to close
    ) -> None:
        return None


class NoLifecycleListener:
    def device_deactivated(self, device_id: uuid.UUID) -> None:  # noqa: ARG002 - no consumer yet
        return None
