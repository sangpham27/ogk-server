"""``ListCommands`` and ``GetCommand``: the parent's view of a device's commands (FR-059,
FR-062, FR-120; research R-73).

Scoped to the household; a device being deleted, or another household's, is 404. Reads show an
open command whose expiry has passed as ``EXPIRED`` (closed by ``EXPIRY`` at ``expires_at``);
the expiry job persists it.
"""

from __future__ import annotations

import datetime as dt
import uuid

from ogk.modules.commands.application.context import CommandsContext
from ogk.modules.commands.domain.command import Command
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound
from ogk.shared.domain.value_objects import ParentScope


class ListCommands:
    def __init__(self, ctx: CommandsContext) -> None:
        self._ctx = ctx

    def execute(
        self,
        scope: ParentScope,
        device_id: uuid.UUID,
        *,
        after: tuple[dt.datetime, uuid.UUID] | None,
        limit: int,
    ) -> tuple[list[Command], bool]:
        ctx = self._ctx

        def read(uow: UnitOfWork) -> tuple[list[Command], bool]:
            if ctx.devices.device(uow, scope.parent_id, device_id) is None:
                raise NotFound()
            items, more = ctx.commands(uow).page(
                scope.parent_id, device_id, after=after, limit=limit
            )
            now = ctx.clock.now()
            return [c.effective(now) for c in items], more

        return ctx.uow.run(read, write=False)


class GetCommand:
    def __init__(self, ctx: CommandsContext) -> None:
        self._ctx = ctx

    def execute(self, scope: ParentScope, command_id: uuid.UUID) -> Command:
        ctx = self._ctx

        def read(uow: UnitOfWork) -> Command:
            command = ctx.commands(uow).get(scope.parent_id, command_id)
            if (
                command is None
                or ctx.devices.device(uow, scope.parent_id, command.device_id) is None
            ):
                raise NotFound()
            return command.effective(ctx.clock.now())

        return ctx.uow.run(read, write=False)
