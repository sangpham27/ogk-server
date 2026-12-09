"""``ProcessHeartbeat``: the REST heartbeat (tasks T116; US3.14, US3.17 - US3.19; FR-093 -
FR-095; R-44, R-45; agent-sync-protocol §6).

1. Whole-heartbeat validation first (``RecordHeartbeatState.validate``): one invalid entry is 422
   ``VALIDATION_FAILED`` and nothing is written, connectivity included.
2. One short write unit of work: the device must still be ACTIVE (a revocation that committed
   since authentication is 403 ``DEVICE_REVOKED``); status and usage are recorded; the effective
   revision is read through ``policies`` (``DevicePolicyFacts.revision_for_sync``, which raises
   it by one when the cached document was signed under another key id).
3. ``sync_required`` = effective revision > the applied revision the device reports.

Heartbeats are telemetry: nothing is audited, so no client address is needed (R-14 applies to
audited writes only). Commands and deletion instructions join with User Stories 6 and 8.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from ogk.modules.device_gateway.application.context import GatewayContext
from ogk.modules.devices.public import HeartbeatState
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound, PermissionDenied

ACTIVE = "ACTIVE"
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


class ProcessHeartbeat:
    def __init__(self, ctx: GatewayContext) -> None:
        self._ctx = ctx

    def execute(self, device: HeartbeatDevice, state: HeartbeatState) -> HeartbeatOutcome:
        ctx = self._ctx
        ctx.record.validate(state)

        def write(uow: UnitOfWork) -> HeartbeatOutcome:
            entry = ctx.directory.device(uow, device.parent_id, device.device_id)
            if entry is None or entry.child_id != device.child_id:
                raise NotFound()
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
            return HeartbeatOutcome(
                server_time=ctx.clock.now(),
                sync_required=latest > state.applied_effective_revision,
                latest_effective_revision=latest,
            )

        return ctx.uow.run(write)
