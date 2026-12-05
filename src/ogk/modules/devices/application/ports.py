"""Consumer-owned ports called after a device is revoked or removed (T093; research R-33, D1).

Both are called once the transaction has committed, each exactly once with the device id, and
never after a rollback. Their adapters belong to the consuming modules:

- ``DeviceConnectionTerminator``: the device gateway closes the device's WebSocket with 4403
  (User Story 3, T122). Until it exists, ``NoConnectionTerminator`` is bound: there are no
  sockets to close.
- ``DeviceLifecycleListener``: commands end their open commands (T166) and privacy marks open
  deletion instructions unconfirmable (T192). Until then, ``NoLifecycleListener`` is bound.

Implementations must not block and must not raise; a failure is logged by the dispatcher.
"""

from __future__ import annotations

import uuid
from typing import Protocol


class DeviceConnectionTerminator(Protocol):
    def terminate(self, device_id: uuid.UUID) -> None: ...


class DeviceLifecycleListener(Protocol):
    def device_deactivated(self, device_id: uuid.UUID) -> None: ...


class NoConnectionTerminator:
    def terminate(self, device_id: uuid.UUID) -> None:  # noqa: ARG002 - no sockets before US3
        return None


class NoLifecycleListener:
    def device_deactivated(self, device_id: uuid.UUID) -> None:  # noqa: ARG002 - no consumer yet
        return None
