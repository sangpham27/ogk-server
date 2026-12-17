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
- A ``CHILD`` confirmation (US8, T267, R-91, R-92) also revokes the device in the same
  transaction (``devices.RevokeDeletedChildDevice``: household ``DEVICE_REVOKED`` with actor
  ``DEVICE`` and the request's client address, no origin; the device's request caused it, so it
  is never ``SYSTEM``; security event reason ``CHILD_DELETED`` with the same address; its other
  open instructions ``UNCONFIRMABLE``). Without an address it is refused
  (``ClientAddressUnavailable``) and nothing changes. Over REST the socket is closed after commit;
  the WebSocket closes it itself once ``deletion.confirm.ok`` was written.
"""

from __future__ import annotations

import uuid

from ogk.modules.privacy.application.context import PrivacyContext
from ogk.modules.privacy.domain.deletion import Confirmation, DeletionScope, InstructionMessage
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import ClientAddressUnavailable, NotFound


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

    def execute(
        self,
        device_id: uuid.UUID,
        instruction_id: uuid.UUID,
        *,
        source_ip: str | None = None,
        close_socket: bool = True,
    ) -> Confirmation:
        ctx = self.ctx

        def write(uow: UnitOfWork) -> Confirmation:
            deletions = ctx.deletions(uow)
            instruction = deletions.device_instruction(device_id, instruction_id)
            if instruction is None:
                raise NotFound()
            revoked = False
            if instruction.is_open:
                child = deletions.scope_of(instruction_id) == DeletionScope.CHILD.value
                if child and not source_ip:
                    # The revocation is audited with the device's address (R-14, R-39): refused
                    # before anything changes; the agent retries, the 30-day job is the backstop.
                    raise ClientAddressUnavailable()
                deletions.confirm(instruction_id, ctx.clock.now())
                if child and source_ip:
                    revoked = ctx.revoke_device.in_transaction(
                        uow,
                        device_id,
                        AuditContext.device(device_id, source_ip),
                        source_ip=source_ip,
                        close_socket=close_socket,
                    )
                instruction = deletions.device_instruction(device_id, instruction_id)
                assert instruction is not None
            return Confirmation(instruction_id, instruction.status, revoked=revoked)

        return ctx.uow.run(write)
