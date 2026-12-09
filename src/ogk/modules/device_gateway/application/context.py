"""Collaborators of the device gateway use cases (wired in ``ogk.bootstrap``)."""

from __future__ import annotations

from dataclasses import dataclass

from ogk.modules.devices.public import DeviceDirectory, RecordHeartbeatState
from ogk.modules.policies.public import DevicePolicyFacts
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWorkFactory


@dataclass(frozen=True)
class GatewayContext:
    uow: UnitOfWorkFactory
    clock: Clock
    directory: DeviceDirectory
    record: RecordHeartbeatState
    policy_facts: DevicePolicyFacts
