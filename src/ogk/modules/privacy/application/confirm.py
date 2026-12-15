"""Delivering and confirming deletion instructions (task T193; FR-080, FR-081, FR-128; research
R-91; websocket-protocol §5.5, §6.6; agent-sync-protocol §6, §8).

- ``DeviceInstructions.open``: the device's open instructions (``PENDING``, ``DELIVERED``), read
  for a WebSocket top-up after ``hello`` and after each heartbeat; nothing is marked there.
- ``DeviceInstructions.mark_delivered``: the WebSocket frame was written: ``PENDING → DELIVERED``
  (a conditional update, so a late callback never moves a settled instruction).
- ``DeviceInstructions.deliver_in``: the REST heartbeat lists every open instruction and marks the
  pending ones ``DELIVERED`` in the heartbeat's own transaction; listed until settled.
- ``ConfirmInstruction``: another device's or an unknown instruction is ``NotFound``. An open one
  becomes ``CONFIRMED`` at the server's time (the agent's ``deleted_at`` is checked by the route,
  never stored); a confirmed one answers ``CONFIRMED`` again and an ``UNCONFIRMABLE`` one answers
  ``UNCONFIRMABLE``, nothing changed (Contract Pack v1.7.0 ``DeletionConfirmation``).
"""

from __future__ import annotations

import uuid

from ogk.modules.privacy.application.context import PrivacyContext
from ogk.modules.privacy.domain.deletion import Confirmation, InstructionMessage
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound


class DeviceInstructions:
    def __init__(self, ctx: PrivacyContext) -> None:
        self.ctx = ctx

    def open(self, device_id: uuid.UUID) -> list[InstructionMessage]:
        ctx = self.ctx
        return ctx.uow.run(lambda uow: ctx.deletions(uow).open_messages(device_id), write=False)

    def mark_delivered(self, device_id: uuid.UUID, instruction_id: uuid.UUID) -> None:
        ctx = self.ctx
        now = ctx.clock.now()
        ctx.uow.run(lambda uow: ctx.deletions(uow).mark_delivered(device_id, [instruction_id], now))

    def deliver_in(self, uow: UnitOfWork, device_id: uuid.UUID) -> list[InstructionMessage]:
        deletions = self.ctx.deletions(uow)
        messages = deletions.open_messages(device_id)
        deletions.mark_delivered(
            device_id, [m.instruction_id for m in messages], self.ctx.clock.now()
        )
        return messages


class ConfirmInstruction:
    def __init__(self, ctx: PrivacyContext) -> None:
        self.ctx = ctx

    def execute(self, device_id: uuid.UUID, instruction_id: uuid.UUID) -> Confirmation:
        ctx = self.ctx

        def write(uow: UnitOfWork) -> Confirmation:
            deletions = ctx.deletions(uow)
            instruction = deletions.device_instruction(device_id, instruction_id)
            if instruction is None:
                raise NotFound()
            if instruction.is_open:
                deletions.confirm(instruction_id, ctx.clock.now())
                instruction = deletions.device_instruction(device_id, instruction_id)
                assert instruction is not None
            return Confirmation(instruction_id, instruction.status)

        return ctx.uow.run(write)
