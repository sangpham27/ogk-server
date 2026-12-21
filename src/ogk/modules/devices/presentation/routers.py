"""Device enrollment HTTP routes (T091; FR-016 - FR-021).

- ``POST /children/{child_id}/enrollment-codes`` (parent): ``consent_acknowledged`` must be
  ``true`` and ``consent_text_version`` well formed, or the request is 422 before anything else.
  Another household's child is answered like a missing one (404, NFR-004). The plaintext code
  appears in this response only.
- ``POST /device/enrollments`` (public, rate limited per address): the agent enrolls with the code
  and receives its credentials, the policy-signing public key, and the heartbeat interval.
- ``POST /device/tokens/refresh`` (public; the refresh token is the credential): rotation, the
  grace re-issue under ``Idempotency-Key``, and reuse detection (T092, R-10).
- Parent device routes (T094): ``GET /children/{child_id}/devices`` (ACTIVE and REVOKED unless a
  ``status`` is given), ``GET``, ``PATCH`` (rename with ``version``) and ``DELETE`` (remove)
  ``/devices/{device_id}``, and ``POST /devices/{device_id}/revoke``.
"""

from __future__ import annotations

import base64
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from ogk.modules.devices.application.child_view import ChildViewIdentity
from ogk.modules.devices.application.manage_devices import DeviceDetails
from ogk.modules.devices.application.services import DevicesServices
from ogk.modules.devices.application.tokens import TokenPair as IssuedTokens
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.presentation.responses import (
    ChildViewProfile,
    ChildViewToken,
    Device,
    EnrollmentCode,
    EnrollmentResult,
    RemainingTime,
    RemainingTimeDevice,
    TokenPair,
)
from ogk.platform.web.auth_guards import (
    ChildViewPrincipal,
    DevicePrincipal,
    SessionPrincipal,
    require_child_view,
    require_device,
    require_session,
)
from ogk.platform.web.idempotency import HEADER, parse_key
from ogk.platform.web.request_context import RequestContext, get_request_context
from ogk.platform.web.timestamps import api_timestamp
from ogk.shared.domain.audit_context import REFRESH_REUSE
from ogk.shared.domain.value_objects import ParentScope

ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]
Context = Annotated[RequestContext, Depends(get_request_context)]
DeviceToken = Annotated[DevicePrincipal, Depends(require_device)]
ChildViewBearer = Annotated[ChildViewPrincipal, Depends(require_child_view)]


HEARTBEAT_INTERVAL_SEC = 60


class EnrollmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pairing_code: str = Field(min_length=8, max_length=9)
    device_fingerprint: str = Field(min_length=16, max_length=128)
    device_name: str = Field(min_length=1, max_length=64)
    agent_version: str = Field(max_length=32)
    os_version: str = Field(max_length=64)


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: uuid.UUID
    refresh_token: str = Field(min_length=1, max_length=256)
    device_fingerprint: str = Field(min_length=16, max_length=128)


def token_pair(tokens: IssuedTokens) -> TokenPair:
    return TokenPair(
        access_token=tokens.access_token,
        access_expires_at=api_timestamp(tokens.access_expires_at),
        refresh_token=tokens.refresh_token,
        refresh_expires_at=api_timestamp(tokens.refresh_expires_at),
        server_time=api_timestamp(tokens.server_time),
    )


class EnrollmentCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consent_acknowledged: StrictBool
    consent_text_version: str = Field(pattern=r"^v[0-9]+(\.[0-9]+)?$")

    @field_validator("consent_acknowledged")
    @classmethod
    def _must_acknowledge(cls, value: bool) -> bool:
        if not value:
            raise ValueError("the consent text must be acknowledged")
        return value


def build_enrollment_router(
    services: DevicesServices, *, signing_public_key: bytes, signing_key_id: str
) -> APIRouter:
    router = APIRouter(tags=["enrollment"])
    public_key = base64.b64encode(signing_public_key).decode()

    @router.post("/children/{child_id}/enrollment-codes", status_code=201)
    def create_enrollment_code(
        child_id: uuid.UUID,
        body: EnrollmentCodeRequest,
        principal: ParentSession,
        context: Context,
    ) -> EnrollmentCode:
        issued = services.issue_code.execute(
            ParentScope(principal.user_id),
            context.audit_context(principal.user_id, "PARENT"),
            child_id,
            consent_text_version=body.consent_text_version,
        )
        return EnrollmentCode(
            code=issued.code.display,
            expires_at=api_timestamp(issued.record.expires_at),
            child_id=issued.record.child_id,
        )

    @router.post("/device/enrollments", status_code=201, tags=["device"])
    def enroll_device(body: EnrollmentRequest, context: Context) -> EnrollmentResult:
        enrolled = services.enroll.execute(
            pairing_code=body.pairing_code,
            fingerprint=body.device_fingerprint,
            name=body.device_name,
            agent_version=body.agent_version,
            os_version=body.os_version,
            source_ip=context.client_ip,
        )
        return EnrollmentResult(
            device_id=enrolled.device.id,
            child_id=enrolled.device.child_id,
            access_token=enrolled.access_token,
            access_expires_at=api_timestamp(enrolled.access_expires_at),
            refresh_token=enrolled.refresh_token,
            refresh_expires_at=api_timestamp(enrolled.refresh_expires_at),
            server_time=api_timestamp(enrolled.server_time),
            policy_signing_public_key=public_key,
            signing_key_id=signing_key_id,
            heartbeat_interval_sec=HEARTBEAT_INTERVAL_SEC,
        )

    @router.post("/device/tokens/refresh", tags=["device"])
    def refresh_device_tokens(
        body: RefreshRequest,
        context: Context,
        idempotency_key: Annotated[str | None, Header(alias=HEADER)] = None,
    ) -> TokenPair:
        tokens = services.refresh.execute(
            device_id=body.device_id,
            refresh_token=body.refresh_token,
            fingerprint=body.device_fingerprint,
            idempotency_key=parse_key(idempotency_key),
            source_ip=context.client_ip,
            # The one implementation of the address rule (R-39): refresh reuse goes ahead without
            # an address, recorded as the device.
            reuse_audit=lambda device, at: context.device_audit_context(
                device, origin=REFRESH_REUSE, run_at=at
            ),
        )
        return token_pair(tokens)

    return router


class RenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)


def device_body(found: DeviceDetails) -> Device:
    device = found.view.device
    view = found.view
    body = {
        "id": str(device.id),
        "child_id": str(device.child_id),
        "name": device.name,
        "status": device.status.value,
        "agent_version": device.agent_version,
        "os_version": device.os_version,
        "enrolled_at": api_timestamp(device.enrolled_at),
        "consent": {
            "given_at": api_timestamp(device.consent_at),
            "text_version": device.consent_text_version,
        },
        "version": device.version,
        "connectivity": {
            "online": found.online,
            "stale": not found.online,
            "last_heartbeat_at": (
                None if view.last_heartbeat_at is None else api_timestamp(view.last_heartbeat_at)
            ),
            "reported_state": view.reported_state,
            "applied_effective_revision": view.applied_effective_revision,
            "latest_effective_revision": found.latest_effective_revision,
            "used_today_sec": found.used_today_sec,
            "remaining_today_sec": found.remaining_today_sec,
        },
    }
    return Device.model_validate(body)


def build_device_router(services: DevicesServices) -> APIRouter:
    router = APIRouter(tags=["devices"])

    @router.get("/children/{child_id}/devices", tags=["children"])
    def list_child_devices(
        child_id: uuid.UUID,
        principal: ParentSession,
        status: Annotated[Literal["ACTIVE", "REVOKED", "REMOVED"] | None, Query()] = None,
    ) -> list[Device]:
        found = services.queries.list_for_child(
            ParentScope(principal.user_id),
            child_id,
            None if status is None else DeviceStatus(status),
        )
        return [device_body(d) for d in found]

    @router.get("/devices/{device_id}")
    def get_device(device_id: uuid.UUID, principal: ParentSession) -> Device:
        return device_body(services.queries.get(ParentScope(principal.user_id), device_id))

    @router.patch("/devices/{device_id}")
    def rename_device(
        device_id: uuid.UUID, body: RenameRequest, principal: ParentSession, context: Context
    ) -> Device:
        renamed = services.rename.execute(
            ParentScope(principal.user_id),
            context.audit_context(principal.user_id, "PARENT"),
            device_id,
            name=body.name,
            version=body.version,
        )
        return device_body(renamed)

    @router.post("/devices/{device_id}/revoke")
    def revoke_device(device_id: uuid.UUID, principal: ParentSession, context: Context) -> Device:
        revoked = services.revoke.execute(
            ParentScope(principal.user_id),
            context.audit_context(principal.user_id, "PARENT"),
            device_id,
        )
        return device_body(revoked)

    @router.delete("/devices/{device_id}", status_code=204)
    def remove_device(device_id: uuid.UUID, principal: ParentSession, context: Context) -> Response:
        services.remove.execute(
            ParentScope(principal.user_id),
            context.audit_context(principal.user_id, "PARENT"),
            device_id,
        )
        return Response(status_code=204)

    @router.post("/device/child-view-tokens", status_code=201, tags=["device", "child-view"])
    def issue_child_view_token(principal: DeviceToken) -> ChildViewToken:
        issued = services.issue_child_view.execute(principal.device_id)
        return ChildViewToken(token=issued.token, expires_at=api_timestamp(issued.expires_at))

    @router.get("/child-view/me", tags=["child-view"])
    def child_view_me(principal: ChildViewBearer) -> ChildViewProfile:
        found = services.child_view.me(
            ChildViewIdentity(
                child_id=principal.child_id,
                device_id=principal.device_id,
                parent_id=principal.parent_id,
            )
        )
        return ChildViewProfile(
            child_id=found.child_id,
            display_name=found.display_name,
            device_id=found.device_id,
            device_name=found.device_name,
            time_zone=found.time_zone,
        )

    @router.get("/child-view/screen-time", tags=["child-view"])
    def child_view_screen_time(principal: ChildViewBearer) -> RemainingTime:
        """Today's quota, grants, used and remaining per own ACTIVE device (FR-072, FR-028)."""
        local_date, lines = services.queries.child_view_screen_time(
            principal.parent_id, principal.child_id
        )
        return RemainingTime(
            local_date=local_date,
            devices=[
                RemainingTimeDevice(
                    device_id=line.device_id,
                    quota_sec=line.quota_sec,
                    granted_extra_sec=line.granted_extra_sec,
                    used_sec=line.used_sec,
                    remaining_sec=line.remaining_sec,
                    stale=line.stale,
                )
                for line in lines
            ],
        )

    return router
