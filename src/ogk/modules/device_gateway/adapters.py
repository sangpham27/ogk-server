"""The gateway's adapters for other modules' ports (tasks T122, T123; research R-33, D1).

- ``SocketTerminator`` implements ``devices.DeviceConnectionTerminator``: after a revoke or remove
  commits, the device's socket closes with ``4403`` and nothing more reaches it (US2.18, US3.15).
- ``PolicyPushNotifier`` implements ``policies.PolicyChangeNotifier``: after a publish commits,
  each raised device gets ``policy.updated`` with only its new ``effective_revision`` (US3.13).

Both are called from ``on_commit`` hooks, on any thread; the registry moves the work onto the
event loop. Neither blocks or raises.
"""

from __future__ import annotations

import uuid

from ogk.modules.device_gateway.registry import ConnectionRegistry


class SocketTerminator:
    def __init__(self, registry: ConnectionRegistry) -> None:
        self._registry = registry

    def terminate(self, device_id: uuid.UUID) -> None:
        self._registry.terminate(device_id)


class PolicyPushNotifier:
    def __init__(self, registry: ConnectionRegistry) -> None:
        self._registry = registry

    def policy_updated(self, device_id: uuid.UUID, effective_revision: int) -> None:
        self._registry.notify(
            device_id, "policy.updated", {"effective_revision": effective_revision}
        )
