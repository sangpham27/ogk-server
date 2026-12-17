"""Collaborators of the activity use cases (wired in ``ogk.bootstrap``)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ogk.modules.activity.application.repositories import EventStore
from ogk.modules.activity.domain.events import EventValidator
from ogk.modules.devices.public import DeviceDirectory, delete_usage_before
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
    deleted_ranges: Callable[
        [UnitOfWork, uuid.UUID], Sequence[tuple[dt.datetime | None, dt.datetime]]
    ] = lambda uow, child_id: ()  # noqa: ARG005 - privacy binds its reader (T413)
    """The child's deleted ranges (privacy tombstones), read once per batch (US8, R-90)."""
    delete_usage: Callable[[UnitOfWork, dt.date, int], int] = delete_usage_before
    """Delete at most ``limit`` daily usage rows before a date: ``devices.public`` (T190, R-95)."""
