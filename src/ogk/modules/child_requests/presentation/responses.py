"""Response models of the child-request routes (Contract Pack v1.8.0 ``ChildRequest``,
``ChildRequestPage``)."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel

from ogk.modules.child_requests.domain.request import ChildRequest as Request
from ogk.platform.web.timestamps import api_timestamp, optional_timestamp

RequestTypeName = Literal["ADDITIONAL_TIME", "BLOCKED_SITE"]
RequestStatusName = Literal["PENDING", "APPROVED", "REJECTED", "EXPIRED"]
CommandStatusName = Literal[
    "PENDING", "DELIVERED", "ACKNOWLEDGED", "EXECUTED", "FAILED", "EXPIRED", "SUPERSEDED"
]


class GrantCommand(BaseModel):
    command_id: uuid.UUID
    status: CommandStatusName


class ChildRequest(BaseModel):
    id: uuid.UUID
    child_id: uuid.UUID
    device_id: uuid.UUID
    type: RequestTypeName
    domain: str | None
    status: RequestStatusName
    created_at: str
    decided_at: str | None
    decision_note: str | None
    grant_command: GrantCommand | None


class ChildRequestPage(BaseModel):
    items: list[ChildRequest]
    next_cursor: str | None


def request_view(request: Request, grant: GrantCommand | None = None) -> ChildRequest:
    return ChildRequest.model_validate(
        {
            "id": request.id,
            "child_id": request.child_id,
            "device_id": request.device_id,
            "type": request.type,
            "domain": request.domain,
            "status": request.status,
            "created_at": api_timestamp(request.created_at),
            "decided_at": optional_timestamp(request.decided_at),
            "decision_note": request.decision_note,
            "grant_command": grant,
        }
    )
