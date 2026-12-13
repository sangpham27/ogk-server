"""``AcknowledgeCommand`` and ``ReportCommandResult``: what the agent tells the server about a
command, over REST or the WebSocket (FR-059, FR-060, FR-062, FR-120; research R-72, R-73).

Both run ``transition`` on the device's own command (another device's, or an unknown id, is
``NotFound``) and persist a change with a conditional update on the status they read; if a
concurrent change won, they answer the stored status. Repeats change nothing. A result for an
``EXPIRED`` command (stored, or due and expired now) is not applied and records one
``LATE_COMMAND_RESULT`` security event with the device id and a reason code only.
"""

from __future__ import annotations

import uuid

from ogk.modules.commands.application.context import CommandsContext
from ogk.modules.commands.domain.command import (
    Acknowledged,
    Command,
    Event,
    InvalidResult,
    Result,
    transition,
)
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import InvalidValue, NotFound

LATE_COMMAND_RESULT = "LATE_COMMAND_RESULT"
LATE_REASON = "COMMAND_EXPIRED"


def _apply(
    ctx: CommandsContext, device_id: uuid.UUID, command_id: uuid.UUID, event: Event
) -> Command:
    if isinstance(event, Result):
        try:
            event.validate()
        except InvalidResult:
            raise InvalidValue("failure_code", "DOES_NOT_MATCH_OUTCOME") from None

    def write(uow: UnitOfWork) -> Command:
        commands = ctx.commands(uow)
        command = commands.for_device(device_id, command_id)
        if command is None:
            raise NotFound()
        outcome = transition(command, event, ctx.clock.now())
        current = outcome.command
        if outcome.changed and not commands.save_transition(command.status, current):
            stored = commands.for_device(device_id, command_id)
            current = stored if stored is not None else command
        if outcome.late:
            ctx.audit.record_security_event(
                uow,
                event_type=LATE_COMMAND_RESULT,
                user_id=None,
                device_id=device_id,
                source_ip=None,
                reason_code=LATE_REASON,
            )
        return current

    return ctx.uow.run(write)


class AcknowledgeCommand:
    def __init__(self, ctx: CommandsContext) -> None:
        self._ctx = ctx

    def execute(self, device_id: uuid.UUID, command_id: uuid.UUID) -> Command:
        return _apply(self._ctx, device_id, command_id, Acknowledged())


class ReportCommandResult:
    def __init__(self, ctx: CommandsContext) -> None:
        self._ctx = ctx

    def execute(
        self, device_id: uuid.UUID, command_id: uuid.UUID, outcome: str, failure_code: str | None
    ) -> Command:
        return _apply(self._ctx, device_id, command_id, Result(outcome, failure_code))
