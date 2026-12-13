"""``OpenCommands``: the device's unacknowledged open commands for a WebSocket connection, in
``seq`` order (US6, T165; research R-71). Read only: over the socket a command becomes
``DELIVERED`` when its own frame was written."""

from __future__ import annotations

import uuid

from ogk.modules.commands.public import Command
from ogk.modules.device_gateway.application.context import GatewayContext
from ogk.platform.db.uow import UnitOfWork


class OpenCommands:
    def __init__(self, ctx: GatewayContext) -> None:
        self._ctx = ctx

    def execute(self, device_id: uuid.UUID) -> list[Command]:
        queue = self._ctx.commands

        def read(uow: UnitOfWork) -> list[Command]:
            return queue.unacknowledged(uow, device_id)

        return self._ctx.uow.run(read, write=False)
