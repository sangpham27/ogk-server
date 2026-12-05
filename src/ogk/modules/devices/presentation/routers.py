"""Device enrollment HTTP routes for parents: pairing codes (T091; FR-016, FR-016a, FR-019).

``consent_acknowledged`` must be ``true`` and ``consent_text_version`` well formed, or the request
is 422 before anything else happens. Another household's child is answered like a missing one
(404, NFR-004). The plaintext code appears in this response only.
"""

from __future__ import annotations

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


def build_enrollment_router(services: DevicesServices) -> APIRouter:
    router = APIRouter(tags=["enrollment"])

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

    return router
