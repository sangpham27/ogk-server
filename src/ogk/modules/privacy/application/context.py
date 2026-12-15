"""Collaborators of the privacy use cases (wired in ``ogk.bootstrap``).

Mutable on purpose: tests replace a collaborator on the one instance the services use.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.audit.public import AuditRecorder
from ogk.modules.households.public import ChildDirectory
from ogk.modules.privacy.application.ports import (
    ActivityDataEraser,
    DeletionJournalPort,
    DeletionKick,
    InstructionNotifier,
)
from ogk.modules.privacy.application.repositories import DeletionRepository
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.ids import IdGenerator


@dataclass
class PrivacyContext:
    uow: UnitOfWorkFactory
    clock: Clock
    ids: IdGenerator
    audit: AuditRecorder
    children: ChildDirectory
    child_devices: Callable[[UnitOfWork, uuid.UUID, uuid.UUID], list[tuple[uuid.UUID, str]]]
    deletions: Callable[[UnitOfWork], DeletionRepository]
    journal: DeletionJournalPort
    notifier: InstructionNotifier
    kick: DeletionKick
    activity_eraser: ActivityDataEraser
    delete_usage: Callable[[UnitOfWork, uuid.UUID, dt.date | None, dt.date, int], int]
