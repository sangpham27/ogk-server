"""Device enrollment HTTP routes (T091; FR-016 - FR-021).

- ``POST /children/{child_id}/enrollment-codes`` (parent): ``consent_acknowledged`` must be
  ``true`` and ``consent_text_version`` well formed, or the request is 422 before anything else.
  Another household's child is answered like a missing one (404, NFR-004). The plaintext code
  appears in this response only.
- ``POST /device/enrollments`` (public, rate limited per address): the agent enrolls with the code
  and receives its credentials, the policy-signing public key, and the heartbeat interval.
"""

from __future__ import annotations

import base64
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from ogk.modules.devices.application.services import DevicesServices
from ogk.platform.web.auth_guards import SessionPrincipal, require_session
from ogk.platform.web.request_context import RequestContext, get_request_context
from ogk.platform.web.timestamps import api_timestamp
from ogk.shared.domain.value_objects import ParentScope

ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]
Context = Annotated[RequestContext, Depends(get_request_context)]


HEARTBEAT_INTERVAL_SEC = 60


class EnrollmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pairing_code: str = Field(min_length=8, max_length=9)
    device_fingerprint: str = Field(min_length=16, max_length=128)
    device_name: str = Field(min_length=1, max_length=64)
    agent_version: str = Field(max_length=32)
    os_version: str = Field(max_length=64)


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
    ) -> dict[str, Any]:
        issued = services.issue_code.execute(
            ParentScope(principal.user_id),
            context.audit_context(principal.user_id, "PARENT"),
            child_id,
            consent_text_version=body.consent_text_version,
        )
        return {
            "code": issued.code.display,
            "expires_at": api_timestamp(issued.record.expires_at),
            "child_id": str(issued.record.child_id),
        }

    @router.post("/device/enrollments", status_code=201, tags=["device"])
    def enroll_device(body: EnrollmentRequest, context: Context) -> dict[str, Any]:
        enrolled = services.enroll.execute(
            pairing_code=body.pairing_code,
            fingerprint=body.device_fingerprint,
            name=body.device_name,
            agent_version=body.agent_version,
            os_version=body.os_version,
            source_ip=context.client_ip,
        )
        return {
            "device_id": str(enrolled.device.id),
            "child_id": str(enrolled.device.child_id),
            "access_token": enrolled.access_token,
            "access_expires_at": api_timestamp(enrolled.access_expires_at),
            "refresh_token": enrolled.refresh_token,
            "refresh_expires_at": api_timestamp(enrolled.refresh_expires_at),
            "server_time": api_timestamp(enrolled.server_time),
            "policy_signing_public_key": public_key,
            "signing_key_id": signing_key_id,
            "heartbeat_interval_sec": HEARTBEAT_INTERVAL_SEC,
        }

    return router
