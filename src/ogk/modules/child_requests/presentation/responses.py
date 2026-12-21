"""Response models of the child-request routes (Contract Pack v1.10.0 ``ChildRequest``,
``ChildRequestPage``)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal

from pydantic import BaseModel

from ogk.modules.child_requests.application.reads import RequestView
from ogk.platform.web.pagination import CursorCodec, InvalidCursor
from ogk.platform.web.timestamps import api_timestamp, optional_timestamp

RequestTypeName = Literal["ADDITIONAL_TIME", "BLOCKED_SITE", "BLOCKED_APP"]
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
    executable: str | None
    status: RequestStatusName
    created_at: str
    decided_at: str | None
    decision_note: str | None
    grant_command: GrantCommand | None


class ChildRequestPage(BaseModel):
    items: list[ChildRequest]
    next_cursor: str | None


def request_view(view: RequestView) -> ChildRequest:
    request = view.request
    grant = None if view.grant is None else {"command_id": view.grant[0], "status": view.grant[1]}
    return ChildRequest.model_validate(
        {
            "id": request.id,
            "child_id": request.child_id,
            "device_id": request.device_id,
            "type": request.type,
            "domain": request.domain,
            "executable": request.executable,
            "status": request.status,
            "created_at": api_timestamp(request.created_at),
            "decided_at": optional_timestamp(request.decided_at),
            "decision_note": request.decision_note,
            "grant_command": grant,
        }
    )


def page_view(
    items: list[RequestView],
    more: bool,
    cursors: CursorCodec,
) -> ChildRequestPage:
    last = items[-1].request if items else None
    next_cursor = (
        cursors.encode({"c": last.created_at.isoformat(), "i": str(last.id)})
        if more and last
        else None
    )
    return ChildRequestPage(items=[request_view(i) for i in items], next_cursor=next_cursor)


def decode_cursor(cursors: CursorCodec, cursor: str | None) -> tuple[dt.datetime, uuid.UUID] | None:
    if cursor is None:
        return None
    position = cursors.decode(cursor)
    try:
        return dt.datetime.fromisoformat(position["c"]), uuid.UUID(position["i"])
    except (KeyError, TypeError, ValueError):
        raise InvalidCursor() from None
