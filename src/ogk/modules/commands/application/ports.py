"""Ports of the ``commands`` module (research R-33, R-70, R-71).

``CommandNotifier`` is called
after a command's transaction commits: the device gateway binds it (T165) to push
``command.deliver`` and ``command.cancelled`` to a connected agent. Until then nothing is pushed;
the agent still receives every open command on (re)connection and in the REST heartbeat.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Protocol

from ogk.modules.commands.domain.command import Command
from ogk.platform.db.uow import UnitOfWork


class CommandNotifier(Protocol):
    def deliver(self, command: Command) -> None: ...

    def cancelled(self, device_id: uuid.UUID, command_ids: Sequence[uuid.UUID]) -> None: ...


class NoCommandNotifier:
    """Pushes nothing (until the gateway binds its notifier, T165)."""

    def deliver(self, command: Command) -> None:  # noqa: ARG002 - pushes nothing
        return None

    def cancelled(
        self,
        device_id: uuid.UUID,  # noqa: ARG002 - pushes nothing
        command_ids: Sequence[uuid.UUID],  # noqa: ARG002 - pushes nothing
    ) -> None:
        return None


class OperationalRetentionStep(Protocol):
    """Another module's rows in ``retention_operational`` (US10, T209; research R-101): the
    job owns the schedule, the cutoff (90 days), the chunks and the log entry; the step deletes
    at most ``limit`` of its rows that ended before ``cutoff``. ``bootstrap`` binds it."""

    log_key: str

    def delete_some(self, uow: UnitOfWork, cutoff: dt.datetime, limit: int) -> int: ...
