"""Commands HTTP routes for parents (T164; FR-056 - FR-062, FR-115, FR-118, FR-121; Contract
Pack v1.5.0 ``issueCommand``, ``listDeviceCommands``, ``getCommand``).

The body is ``{type}`` only (extra fields 422). The request hash covers the device and the type,
so an ``Idempotency-Key`` reused for another device or type is 422 ``IDEMPOTENCY_KEY_REUSED``.
The client address is required before the use case runs (503, nothing created).
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict

from ogk.modules.commands.application.services import CommandsServices
from ogk.modules.commands.domain.command import Command as DomainCommand
from ogk.modules.commands.presentation.responses import Command, CommandPage, CommandStatusResponse
from ogk.platform.web.auth_guards import (
    DevicePrincipal,
    SessionPrincipal,
    require_device,
    require_session,
)
from ogk.platform.web.idempotency import (
    HEADER,
    REPLAY_HEADER,
    check_replay,
    parse_key,
    request_hash,
)
from ogk.platform.web.pagination import DEFAULT_LIMIT, Cursor, CursorCodec, InvalidCursor, Limit
from ogk.platform.web.request_context import RequestContext, get_request_context
from ogk.platform.web.timestamps import api_timestamp, optional_timestamp
from ogk.shared.domain.value_objects import ParentScope

ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]
Context = Annotated[RequestContext, Depends(get_request_context)]
DeviceBearer = Annotated[DevicePrincipal, Depends(require_device)]


class CommandCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["LOCK", "UNLOCK", "GRANT_EXTRA_TIME"]


class CommandResult(BaseModel):
    """The contract's ``CommandResult``; no other field. Errors name fields, never values."""

    model_config = ConfigDict(extra="forbid")
    outcome: Literal["EXECUTED", "FAILED"]
    executed_at: AwareDatetime
    failure_code: (
        Literal["EXPIRED_ON_DEVICE", "SUPERSEDED_ON_DEVICE", "ENFORCEMENT_ERROR", "NOT_APPLICABLE"]
        | None
    ) = None


def status_view(command: DomainCommand) -> CommandStatusResponse:
    return CommandStatusResponse.model_validate(
        {"command_id": command.id, "status": command.status}
    )


def build_device_command_router(services: CommandsServices) -> APIRouter:
    """The agent's acknowledgements and results (T374; Contract Pack v1.5.0)."""
    router = APIRouter(tags=["device"])

    @router.post("/device/commands/{command_id}/acknowledgements")
    def device_ack_command(command_id: uuid.UUID, device: DeviceBearer) -> CommandStatusResponse:
        return status_view(services.acknowledge.execute(device.device_id, command_id))

    @router.post("/device/commands/{command_id}/results")
    def device_command_result(
        command_id: uuid.UUID, body: CommandResult, device: DeviceBearer
    ) -> CommandStatusResponse:
        return status_view(
            services.report_result.execute(
                device.device_id, command_id, body.outcome, body.failure_code
            )
        )

    return router


def command_view(command: DomainCommand) -> Command:
    return Command.model_validate(
        {
            "id": command.id,
            "device_id": command.device_id,
            "type": command.type,
            "grant_minutes": command.grant_minutes,
            "seq": command.seq,
            "status": command.status,
            "origin": command.origin,
            "child_request_id": command.child_request_id,  # a child request's grant (US10)
            "created_at": api_timestamp(command.created_at),
            "expires_at": api_timestamp(command.expires_at),
            "delivered_at": optional_timestamp(command.delivered_at),
            "acknowledged_at": optional_timestamp(command.acknowledged_at),
            "completed_at": optional_timestamp(command.completed_at),
            "failure_code": command.failure_code,
        }
    )


def build_command_router(services: CommandsServices, cursors: CursorCodec) -> APIRouter:
    router = APIRouter(tags=["commands"])

    @router.post("/devices/{device_id}/commands", status_code=201)
    def issue_command(
        device_id: uuid.UUID,
        body: CommandCreate,
        *,
        principal: ParentSession,
        response: Response,
        context: Context,
        idempotency_key: Annotated[str | None, Header(alias=HEADER)] = None,
    ) -> Command:
        key = parse_key(idempotency_key)
        digest = request_hash({"device_id": str(device_id), "type": body.type})
        issued = services.issue.execute(
            ParentScope(principal.user_id),
            context.audit_context(principal.user_id, "PARENT"),
            device_id,
            body.type,
            idempotency_key=key,
            request_hash=digest,
        )
        if issued.replay_of is not None:
            check_replay(issued.replay_of, digest)
            response.status_code = 200
            response.headers[REPLAY_HEADER] = "true"
        return command_view(issued.command)

    @router.get("/devices/{device_id}/commands")
    def list_device_commands(
        device_id: uuid.UUID,
        principal: ParentSession,
        limit: Limit = DEFAULT_LIMIT,
        cursor: Cursor = None,
    ) -> CommandPage:
        commands, more = services.list_commands.execute(
            ParentScope(principal.user_id), device_id, after=_decode(cursors, cursor), limit=limit
        )
        last = commands[-1] if commands else None
        next_cursor = (
            cursors.encode({"c": last.created_at.isoformat(), "i": str(last.id)})
            if more and last
            else None
        )
        return CommandPage(items=[command_view(c) for c in commands], next_cursor=next_cursor)

    @router.get("/commands/{command_id}")
    def get_command(command_id: uuid.UUID, principal: ParentSession) -> Command:
        return command_view(
            services.get_command.execute(ParentScope(principal.user_id), command_id)
        )

    return router


def _decode(cursors: CursorCodec, cursor: str | None) -> tuple[dt.datetime, uuid.UUID] | None:
    if cursor is None:
        return None
    position = cursors.decode(cursor)
    try:
        return dt.datetime.fromisoformat(position["c"]), uuid.UUID(position["i"])
    except (KeyError, TypeError, ValueError):
        raise InvalidCursor() from None
