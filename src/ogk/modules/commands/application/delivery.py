"""Delivery bookkeeping for the device gateway (FR-059, FR-062; research R-71).

- ``DeviceCommandQueue.unacknowledged``: the device's open commands not yet acknowledged and
  not due, in ``seq`` order (sent after every ``hello`` and listed in every REST heartbeat).
- ``DeviceCommandQueue.deliver_in``: the same list inside the caller's (heartbeat) transaction,
  with the ``PENDING`` ones marked ``DELIVERED`` before the response; the device's overdue open
  commands are stored ``EXPIRED`` first (the lazy check on a write path, R-73).
- ``MarkDelivered``: the written-callback of a ``command.deliver`` frame; a conditional
  ``PENDING → DELIVERED`` (an ack that came first, or any later status, wins).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from ogk.modules.commands.application.context import CommandsContext
from ogk.modules.commands.application.repositories import CommandRepository
from ogk.modules.commands.domain.command import Command, Delivered, transition
from ogk.modules.commands.domain.values import PENDING
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork

HEARTBEAT_LIMIT = 50


class DeviceCommandQueue:
    def __init__(self, clock: Clock, commands: Callable[[UnitOfWork], CommandRepository]) -> None:
        self._clock = clock
        self._commands = commands

    def unacknowledged(
        self, uow: UnitOfWork, device_id: uuid.UUID, limit: int = HEARTBEAT_LIMIT
    ) -> list[Command]:
        return self._commands(uow).unacknowledged(device_id, self._clock.now(), limit)

    def deliver_in(
        self, uow: UnitOfWork, device_id: uuid.UUID, limit: int = HEARTBEAT_LIMIT
    ) -> list[Command]:
        repository = self._commands(uow)
        now = self._clock.now()
        repository.expire_due(now, device_id)  # the lazy check, stored on a write path (R-73)
        listed = []
        for found in repository.unacknowledged(device_id, now, limit):
            command = found
            if found.status == PENDING:
                outcome = transition(found, Delivered(), now)
                if outcome.changed and repository.save_transition(PENDING, outcome.command):
                    command = outcome.command
            listed.append(command)
        return listed


class MarkDelivered:
    def __init__(self, ctx: CommandsContext) -> None:
        self._ctx = ctx

    def execute(self, device_id: uuid.UUID, command_id: uuid.UUID) -> None:
        ctx = self._ctx

        def write(uow: UnitOfWork) -> None:
            repository = ctx.commands(uow)
            command = repository.for_device(device_id, command_id)
            if command is None or command.status != PENDING:
                return
            outcome = transition(command, Delivered(), ctx.clock.now())
            if outcome.changed:
                repository.save_transition(PENDING, outcome.command)

        ctx.uow.run(write)
