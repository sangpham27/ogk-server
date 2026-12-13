"""The gateway's adapters for other modules' ports (tasks T122, T123; research R-33, D1).

- ``SocketTerminator`` implements ``devices.DeviceConnectionTerminator``: after a revoke or remove
  commits, the device's socket closes with ``4403`` and nothing more reaches it (US2.18, US3.15).
- ``PolicyPushNotifier`` implements ``policies.PolicyChangeNotifier``: after a publish commits,
  each raised device gets ``policy.updated`` with only its new ``effective_revision`` (US3.13).
- ``CommandPushNotifier`` implements ``commands.CommandNotifier`` (US6, T165, R-70, R-71): after
  an issue commits, a connected agent gets ``command.cancelled`` for each superseded command and
  ``command.deliver`` for the new one; the frame's written-callback marks it ``DELIVERED`` in
  the thread pool (``bind`` gives it ``commands``' ``MarkDelivered``).

Both are called from ``on_commit`` hooks, on any thread; the registry moves the work onto the
event loop. Neither blocks or raises.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence

import anyio.to_thread

from ogk.modules.commands.public import Command, delivery_payload
from ogk.modules.device_gateway.registry import ConnectionRegistry, Written

MarkDelivered = Callable[[uuid.UUID, uuid.UUID], None]


def written_callback(
    mark: MarkDelivered | None, device_id: uuid.UUID, command_id: uuid.UUID
) -> Written | None:
    """The ``DELIVERED`` mark, run in the thread pool once the frame was written (R-71)."""
    if mark is None:
        return None

    async def written() -> None:
        await anyio.to_thread.run_sync(mark, device_id, command_id)

    return written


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


class CommandPushNotifier:
    def __init__(self, registry: ConnectionRegistry) -> None:
        self._registry = registry
        self._mark: MarkDelivered | None = None

    def bind(self, mark: MarkDelivered) -> None:
        self._mark = mark

    def deliver(self, command: Command) -> None:
        self._registry.notify_command(
            command.device_id,
            command.id,
            delivery_payload(command),
            written_callback(self._mark, command.device_id, command.id),
        )

    def cancelled(self, device_id: uuid.UUID, command_ids: Sequence[uuid.UUID]) -> None:
        for command_id in command_ids:
            self._registry.cancel_command(device_id, command_id, "SUPERSEDED")
