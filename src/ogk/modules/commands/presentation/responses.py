"""Commands response bodies, named like their contracts/openapi.yaml schemas (Contract Pack
v1.5.0)."""

from __future__ import annotations

import uuid
from typing import Literal

from ogk.platform.web.responses import ResponseBody, Timestamp


class Command(ResponseBody):
    id: uuid.UUID
    device_id: uuid.UUID
    type: Literal["LOCK", "UNLOCK", "GRANT_EXTRA_TIME"]
    grant_minutes: Literal[15] | None
    seq: int
    status: Literal[
        "PENDING", "DELIVERED", "ACKNOWLEDGED", "EXECUTED", "FAILED", "EXPIRED", "SUPERSEDED"
    ]
    origin: Literal["PARENT", "CHILD_REQUEST"]
    child_request_id: uuid.UUID | None
    created_at: Timestamp
    expires_at: Timestamp
    delivered_at: Timestamp | None
    acknowledged_at: Timestamp | None
    completed_at: Timestamp | None
    failure_code: str | None


class CommandStatusResponse(ResponseBody):
    command_id: uuid.UUID
    status: Literal[
        "PENDING", "DELIVERED", "ACKNOWLEDGED", "EXECUTED", "FAILED", "EXPIRED", "SUPERSEDED"
    ]


class CommandPage(ResponseBody):
    items: list[Command]
    next_cursor: str | None
