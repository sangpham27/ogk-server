"""Identity response bodies, named like their contracts/openapi.yaml schemas (task T300)."""

from __future__ import annotations

import uuid
from typing import Literal

from ogk.platform.web.responses import ResponseBody, Timestamp


class SessionInfo(ResponseBody):
    user_id: uuid.UUID
    role: Literal["PARENT", "ADMIN"]
    csrf_token: str
    expires_at: Timestamp
    must_change_password: bool


class ParentProfile(ResponseBody):
    id: uuid.UUID
    email: str
    display_name: str


class ParentAccount(ResponseBody):
    """Account metadata only; never children, devices or activity data."""

    id: uuid.UUID
    email: str
    display_name: str
    status: Literal["ACTIVE", "DISABLED", "PURGING"]
    must_change_password: bool
    locked_until: Timestamp | None
    created_at: Timestamp


class ParentProvisioned(ParentAccount):
    temporary_password: str
    temporary_password_expires_at: Timestamp


class ParentAccountPage(ResponseBody):
    items: list[ParentAccount]
    next_cursor: str | None


class TemporaryPassword(ResponseBody):
    temporary_password: str
    expires_at: Timestamp
