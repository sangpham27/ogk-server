"""Collaborators shared by the households use cases (wired in ``ogk.bootstrap``)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.audit.public import AuditRecorder
from ogk.modules.households.application.ports import (
    ChildPolicyInitializer,
    ChildTimeZoneChanged,
)
from ogk.modules.households.domain.repositories import ChildRepository
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.ids import IdGenerator


@dataclass(frozen=True)
class HouseholdsContext:
    uow: UnitOfWorkFactory
    children: Callable[[UnitOfWork], ChildRepository]
    clock: Clock
    ids: IdGenerator
    audit: AuditRecorder
    policy_initializer: ChildPolicyInitializer  # bound to policies (T113)
    time_zone_changed: ChildTimeZoneChanged  # bound to policies (T323)
