"""``ProcessHeartbeat``: the REST heartbeat (tasks T116; US3.14, US3.17 - US3.19; FR-093 -
FR-095; R-44, R-45; agent-sync-protocol §6).

1. Whole-heartbeat validation first (``RecordHeartbeatState.validate``): one invalid entry is 422
   ``VALIDATION_FAILED`` and nothing is written, connectivity included.
2. One short write unit of work: the device must still be ACTIVE (a revocation that committed
   since authentication is 403 ``DEVICE_REVOKED``); status and usage are recorded; the effective
   revision is read through ``policies`` (``DevicePolicyFacts.revision_for_sync``, which raises
   it by one when the cached document was signed under another key id).
3. ``sync_required`` = effective revision > the applied revision the device reports.

4. Over REST only (``deliver_commands``): the device's unacknowledged open commands (seq order,
   at most 50) in the same transaction, the ``PENDING`` ones marked ``DELIVERED`` before the
   response (US6, R-71). The WebSocket heartbeat marks nothing: there a command is ``DELIVERED``
   once its own frame was written.

Heartbeats are telemetry: nothing is audited, so no client address is needed (R-14 applies to
audited writes only).

5. Over REST only, too: the device's open deletion instructions, the ``PENDING`` ones marked
   ``DELIVERED`` in the same transaction; listed until confirmed or closed (US8, T193, R-91).

6. A ``DELETION_PENDING`` device (its child was deleted; US8, T267, R-92) is in deletion-only
   mode: nothing is recorded, ``sync_required`` is false and only its instructions are listed.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from ogk.modules.commands.public import Command
from ogk.modules.device_gateway.application.context import GatewayContext
from ogk.modules.devices.public import HeartbeatState
from ogk.modules.privacy.public import InstructionMessage
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound, PermissionDenied

ACTIVE = "ACTIVE"
DELETION_PENDING = "DELETION_PENDING"
HEARTBEAT_INTERVAL_SEC = 60  # Constitution IX; contract next_heartbeat_sec const 60


@dataclass(frozen=True, slots=True)
class HeartbeatDevice:
    """The authenticated device."""

    device_id: uuid.UUID
    child_id: uuid.UUID
    parent_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class HeartbeatOutcome:
    server_time: dt.datetime
    sync_required: bool
    latest_effective_revision: int
    next_heartbeat_sec: int = HEARTBEAT_INTERVAL_SEC
    commands: tuple[Command, ...] = ()
    instructions: tuple[InstructionMessage, ...] = ()


class ProcessHeartbeat:
    def __init__(self, ctx: GatewayContext) -> None:
        self._ctx = ctx

    def execute(
        self, device: HeartbeatDevice, state: HeartbeatState, *, deliver_commands: bool = False
    ) -> HeartbeatOutcome:
        ctx = self._ctx
        ctx.record.validate(state)

        def write(uow: UnitOfWork) -> HeartbeatOutcome:
            entry = ctx.directory.device(
                uow, device.parent_id, device.device_id, include_deletion_pending=True
            )
            if entry is None or entry.child_id != device.child_id:
                raise NotFound()
            if entry.status == DELETION_PENDING:
                return self._deletion_only(uow, device, state, deliver_commands)
            if entry.status != ACTIVE:
                raise PermissionDenied(
                    code="DEVICE_REVOKED",
                    message="This device was revoked. Enroll it again with a new pairing code.",
                )
            ctx.record.record(
                uow,
                device_id=device.device_id,
                parent_id=device.parent_id,
                child_id=device.child_id,
                state=state,
            )
            latest = ctx.policy_facts.revision_for_sync(
                uow, device_id=device.device_id, child_id=device.child_id
            )
            commands: tuple[Command, ...] = ()
            instructions: tuple[InstructionMessage, ...] = ()
            if deliver_commands:
                commands = tuple(ctx.commands.deliver_in(uow, device.device_id))
                instructions = tuple(ctx.instructions.deliver_in(uow, device.device_id))
            return HeartbeatOutcome(
                server_time=ctx.clock.now(),
                sync_required=latest > state.applied_effective_revision,
                latest_effective_revision=latest,
                commands=commands,
                instructions=instructions,
            )

        return ctx.uow.run(write)

    def _deletion_only(
        self,
        uow: UnitOfWork,
        device: HeartbeatDevice,
        state: HeartbeatState,
        deliver_instructions: bool,
    ) -> HeartbeatOutcome:
        """A deleted child's device (US8, FR-079a, R-92): nothing is recorded, no policy is
        offered (its revision is echoed back), no command; only its open instructions."""
        ctx = self._ctx
        instructions: tuple[InstructionMessage, ...] = ()
        if deliver_instructions:
            instructions = tuple(ctx.instructions.deliver_in(uow, device.device_id))
        return HeartbeatOutcome(
            server_time=ctx.clock.now(),
            sync_required=False,
            latest_effective_revision=state.applied_effective_revision,
            instructions=instructions,
        )
