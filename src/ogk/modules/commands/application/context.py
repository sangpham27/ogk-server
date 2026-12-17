"""Collaborators of the commands use cases (wired in ``ogk.bootstrap``).

Mutable on purpose: tests replace a collaborator (for example the device directory, to commit a
revoke between the read and the write) on the one instance the services use.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.audit.public import AuditRecorder
from ogk.modules.commands.application.ports import CommandNotifier, OperationalRetentionStep
from ogk.modules.commands.application.repositories import CommandRepository
from ogk.modules.devices.public import DeviceDirectory
from ogk.modules.households.public import ChildDirectory
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.ids import IdGenerator


@dataclass
class CommandsContext:
    uow: UnitOfWorkFactory
    clock: Clock
    ids: IdGenerator
    audit: AuditRecorder
    devices: DeviceDirectory
    children: ChildDirectory
    allocate_seq: Callable[..., int | None]
    commands: Callable[[UnitOfWork], CommandRepository]
    notifier: CommandNotifier
    # Resolved child requests in retention_operational (US10, T209); bound in bootstrap.
    request_retention: OperationalRetentionStep | None = None
