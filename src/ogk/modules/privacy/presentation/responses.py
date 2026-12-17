"""Privacy response bodies, named like their contracts/openapi.yaml schemas (Contract Pack
v1.7.0)."""

from __future__ import annotations

import uuid
from typing import Literal

from ogk.platform.web.responses import ResponseBody, Timestamp


class DeletionDevice(ResponseBody):
    device_id: uuid.UUID
    status: Literal["PENDING", "DELIVERED", "CONFIRMED", "UNCONFIRMABLE"]
    confirmed_at: Timestamp | None


class DeletionRequest(ResponseBody):
    id: uuid.UUID
    child_id: uuid.UUID
    range_start: Timestamp | None
    range_end: Timestamp | None
    server_status: Literal["IN_PROGRESS", "COMPLETED"]
    server_completed_at: Timestamp | None
    devices: list[DeletionDevice]
    created_at: Timestamp


class DeletionRequestPage(ResponseBody):
    items: list[DeletionRequest]
    next_cursor: str | None
