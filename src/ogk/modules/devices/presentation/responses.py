"""Device response bodies, named like their contracts/openapi.yaml schemas (task T300).

``Device.connectivity.latest_effective_revision`` is in the contract but nothing produces it
before policies are published (User Story 3); it is added then, so the answer never carries a
``null`` the contract does not allow.
"""

from __future__ import annotations

import uuid
from typing import Literal

from ogk.platform.web.responses import ResponseBody, Timestamp

ReportedState = Literal["ACTIVE", "LOCKED", "QUOTA_LOCKED", "SCHEDULE_LOCKED", "IDLE"]


class EnrollmentCode(ResponseBody):
    code: str
    expires_at: Timestamp
    child_id: uuid.UUID


class TokenPair(ResponseBody):
    access_token: str
    access_expires_at: Timestamp
    refresh_token: str
    refresh_expires_at: Timestamp
    server_time: Timestamp


class EnrollmentResult(TokenPair):
    device_id: uuid.UUID
    child_id: uuid.UUID
    policy_signing_public_key: str
    signing_key_id: str
    heartbeat_interval_sec: int


class DeviceConsent(ResponseBody):
    given_at: Timestamp
    text_version: str


class DeviceConnectivity(ResponseBody):
    online: bool
    stale: bool
    last_heartbeat_at: Timestamp | None
    reported_state: ReportedState | None
    applied_effective_revision: int | None
    used_today_sec: int | None
    remaining_today_sec: int | None


class Device(ResponseBody):
    id: uuid.UUID
    child_id: uuid.UUID
    name: str
    status: Literal["ACTIVE", "REVOKED", "REMOVED"]
    agent_version: str
    os_version: str
    enrolled_at: Timestamp
    consent: DeviceConsent
    version: int
    connectivity: DeviceConnectivity


class ChildViewToken(ResponseBody):
    token: str
    expires_at: Timestamp


class ChildViewProfile(ResponseBody):
    child_id: uuid.UUID
    display_name: str
    device_id: uuid.UUID
    device_name: str
    time_zone: str
