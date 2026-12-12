"""Collaborators of the activity use cases (wired in ``ogk.bootstrap``)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.activity.application.repositories import EventStore
from ogk.modules.activity.domain.events import EventValidator
from ogk.modules.devices.public import DeviceDirectory
from ogk.modules.policies.public import PolicyMembership
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory


@dataclass(frozen=True)
class ActivityContext:
    uow: UnitOfWorkFactory
    clock: Clock
    directory: DeviceDirectory
    membership: PolicyMembership
    validator: EventValidator
    events: Callable[[UnitOfWork], EventStore]
