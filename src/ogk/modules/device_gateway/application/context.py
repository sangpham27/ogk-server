"""Collaborators of the device gateway use cases (wired in ``ogk.bootstrap``)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ogk.modules.commands.public import Command, DeviceCommandQueue
from ogk.modules.devices.public import DeviceDirectory, RecordHeartbeatState
from ogk.modules.policies.public import DevicePolicyFacts
from ogk.modules.privacy.public import Confirmation, DeviceInstructions
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWorkFactory


class AuthenticatedDevice(Protocol):
    """What ``devices`` answers for a valid access token of an ACTIVE device, or of a
    ``DELETION_PENDING`` one (``deletion_pending``: deletion-only mode, US8, R-92)."""

    @property
    def device_id(self) -> uuid.UUID: ...

    @property
    def parent_id(self) -> uuid.UUID: ...

    @property
    def child_id(self) -> uuid.UUID: ...

    @property
    def expires_at(self) -> dt.datetime: ...

    @property
    def deletion_pending(self) -> bool: ...


@dataclass(frozen=True)
class GatewayContext:
    uow: UnitOfWorkFactory
    clock: Clock
    directory: DeviceDirectory
    record: RecordHeartbeatState
    policy_facts: DevicePolicyFacts
    # ``devices``' access-token check; raises 401 / 403 errors like the REST resolver (R-10),
    # but admits a deleted child's device (deletion-only mode, US8, R-92).
    authenticate: Callable[[str], AuthenticatedDevice]
    # commands (US6, T165): the unacknowledged list, and the agent's acks, results and marks.
    commands: DeviceCommandQueue
    acknowledge: Callable[[uuid.UUID, uuid.UUID], Command]
    report_result: Callable[[uuid.UUID, uuid.UUID, str, str | None], Command]
    mark_delivered: Callable[[uuid.UUID, uuid.UUID], None]
    # privacy (US8, T193, R-91): open deletion instructions and the agent's confirmations; a
    # CHILD confirmation revokes the device and leaves closing the socket to the gateway.
    instructions: DeviceInstructions
    # (device id, instruction id, the handshake's client address or None)
    confirm_instruction: Callable[[uuid.UUID, uuid.UUID, str | None], Confirmation]
