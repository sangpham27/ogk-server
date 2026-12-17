"""The gateway's adapters for other modules' ports (tasks T122, T123; research R-33, D1).

- ``SocketTerminator`` implements ``devices.DeviceConnectionTerminator``: after a revoke or remove
  commits, the device's socket closes with ``4403`` and nothing more reaches it (US2.18, US3.15).
- ``PolicyPushNotifier`` implements ``policies.PolicyChangeNotifier``: after a publish commits,
  each raised device gets ``policy.updated`` with only its new ``effective_revision`` (US3.13).
- ``CommandPushNotifier`` implements ``commands.CommandNotifier`` (US6, T165, R-70, R-71): after
  an issue commits, a connected agent gets ``command.cancelled`` for each superseded command and
  ``command.deliver`` for the new one; the frame's written-callback marks it ``DELIVERED`` in
  the thread pool (``bind`` gives it ``commands``' ``MarkDelivered``).

- ``InstructionPushNotifier`` implements ``privacy.InstructionNotifier`` (US8, T193, R-91): after
  a deletion commits, each connected device gets ``deletion.instruction`` for its open
  instructions; the written callback marks one ``DELIVERED`` (``bind`` gives it privacy's
  ``DeviceInstructions``). An unconnected device is skipped without reading anything.

Both are called from ``on_commit`` hooks, on any thread; the registry moves the work onto the
event loop. Neither blocks or raises.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from typing import Any

import anyio.to_thread

from ogk.modules.commands.public import Command, delivery_payload
from ogk.modules.device_gateway.registry import ConnectionRegistry, Written
from ogk.modules.privacy.public import DeviceInstructions, InstructionMessage
from ogk.platform.web.timestamps import api_timestamp, optional_timestamp

log = logging.getLogger("ogk.device_gateway")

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


def instruction_payload(message: InstructionMessage) -> dict[str, Any]:
    """Exactly the contract's ``DeletionInstruction`` (websocket §6.6, the REST heartbeat list)."""
    return {
        "instruction_id": str(message.instruction_id),
        "deletion_request_id": str(message.deletion_request_id),
        "child_id": str(message.child_id),
        "scope": message.scope,
        "range_start": optional_timestamp(message.range_start),
        "range_end": api_timestamp(message.range_end),
    }


def instruction_posts(
    instructions: DeviceInstructions | None,
    device_id: uuid.UUID,
    messages: Sequence[InstructionMessage],
) -> list[tuple[uuid.UUID, dict[str, Any], Written | None]]:
    mark = None if instructions is None else instructions.mark_delivered
    return [
        (
            m.instruction_id,
            instruction_payload(m),
            written_callback(mark, device_id, m.instruction_id),
        )
        for m in messages
    ]


class InstructionPushNotifier:
    def __init__(self, registry: ConnectionRegistry) -> None:
        self._registry = registry
        self._instructions: DeviceInstructions | None = None

    def bind(self, instructions: DeviceInstructions) -> None:
        self._instructions = instructions

    def post(self, device_ids: Sequence[uuid.UUID]) -> None:
        instructions = self._instructions
        if instructions is None:
            return
        for device_id in device_ids:
            if not self._registry.has_connection(device_id):
                continue
            try:
                messages = instructions.open(device_id)
            except Exception:  # best effort: the next top-up delivers them
                log.exception("instruction push failed", extra={"event": "ws_instruction_push"})
                continue
            self._registry.notify_instructions(
                device_id, instruction_posts(instructions, device_id, messages)
            )
