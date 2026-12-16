"""``POST /device/heartbeats``, the REST fallback of the WebSocket heartbeat (tasks T116; US3.14,
US3.17 - US3.19; FR-093 - FR-095; R-44, R-45; agent-sync-protocol §6).

A device access token only. The body is the contract's ``Heartbeat`` (unknown fields refused).
The ``used_sec`` range and the backfill length are checked by the use case, not here, so
``details[].field`` names the entry as the agent needs it (``usage_backfill[3].used_sec``, R-45).
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ogk.modules.commands.public import delivery_payload
from ogk.modules.device_gateway.adapters import instruction_payload
from ogk.modules.device_gateway.application.heartbeat import HeartbeatDevice
from ogk.modules.device_gateway.application.services import GatewayServices
from ogk.modules.devices.public import HeartbeatState, UsageReport
from ogk.platform.web.auth_guards import DevicePrincipal, require_device_or_deletion_pending
from ogk.platform.web.responses import ResponseBody, Timestamp
from ogk.platform.web.timestamps import api_timestamp

# The heartbeat serves a deleted child's device in deletion-only mode too (US8, R-92).
DeviceBearer = Annotated[DevicePrincipal, Depends(require_device_or_deletion_pending)]
ReportedState = Literal["ACTIVE", "LOCKED", "QUOTA_LOCKED", "SCHEDULE_LOCKED", "IDLE"]


class UsageEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    local_date: dt.date
    used_sec: int


class Heartbeat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    applied_effective_revision: int = Field(ge=0)
    state: ReportedState
    agent_version: str = Field(max_length=32)
    usage: UsageEntry
    usage_backfill: list[UsageEntry] = Field(default_factory=list)


class DeliveredCommand(ResponseBody):
    command_id: uuid.UUID
    seq: int
    type: Literal["LOCK", "UNLOCK", "GRANT_EXTRA_TIME"]
    grant_minutes: int | None
    created_at: Timestamp
    expires_at: Timestamp


class DeletionInstruction(ResponseBody):
    instruction_id: uuid.UUID
    deletion_request_id: uuid.UUID
    child_id: uuid.UUID
    scope: Literal["ACTIVITY", "CHILD"]
    range_start: Timestamp | None
    range_end: Timestamp


class HeartbeatResult(ResponseBody):
    server_time: Timestamp
    sync_required: bool
    latest_effective_revision: int
    commands: list[DeliveredCommand]
    deletion_instructions: list[DeletionInstruction]
    next_heartbeat_sec: int


def _report(entry: UsageEntry) -> UsageReport:
    return UsageReport(entry.local_date, entry.used_sec)


def heartbeat_state(body: Heartbeat) -> HeartbeatState:
    """The use case's input; the WebSocket ``heartbeat`` payload is the same object (§5.1)."""
    return HeartbeatState(
        reported_state=body.state,
        applied_effective_revision=body.applied_effective_revision,
        agent_version=body.agent_version,
        usage=_report(body.usage),
        backfill=tuple(_report(e) for e in body.usage_backfill),
    )


def build_rest_fallback_router(services: GatewayServices) -> APIRouter:
    router = APIRouter(tags=["device"])

    @router.post("/device/heartbeats")
    def device_heartbeat(body: Heartbeat, principal: DeviceBearer) -> HeartbeatResult:
        outcome = services.heartbeat.execute(
            HeartbeatDevice(
                device_id=principal.device_id,
                child_id=principal.child_id,
                parent_id=principal.parent_id,
            ),
            heartbeat_state(body),
            deliver_commands=True,
        )
        return HeartbeatResult(
            server_time=api_timestamp(outcome.server_time),
            sync_required=outcome.sync_required,
            latest_effective_revision=outcome.latest_effective_revision,
            commands=[
                DeliveredCommand.model_validate(delivery_payload(c)) for c in outcome.commands
            ],
            deletion_instructions=[
                DeletionInstruction.model_validate(instruction_payload(i))
                for i in outcome.instructions
            ],
            next_heartbeat_sec=outcome.next_heartbeat_sec,
        )

    return router
