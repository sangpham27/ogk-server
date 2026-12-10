"""Parent policy routes (tasks T112; contract tag ``policies``; US3.3 - US3.8).

- ``GET /children/{child_id}/policy``, ``GET .../policy/versions`` (newest first, cursor
  pagination), ``GET .../policy/versions/{version}``, ``POST .../policy/versions`` (publish).
- ``GET /devices/{device_id}/policy`` (the governing policy and revisions), ``POST
  /devices/{device_id}/policy/versions`` (override: ``expected_version`` 0 creates it) and
  ``DELETE /devices/{device_id}/policy`` (override removal).

A parent session only: a device or child-view token is 401. The client IP is resolved before the
use case runs, so a write without one is 503 and writes nothing (R-40). The request's
``content`` is checked by the domain validator, so every invalid field gets its own ``field``
and ``issue`` (FR-024 - FR-038). ``/device/policy`` comes with T314.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from ogk.modules.policies.application.services import PoliciesServices
from ogk.modules.policies.presentation.responses import (
    DevicePolicyView,
    PolicyPublishResult,
    PolicyVersionPage,
    PolicyView,
    policy_view,
    publish_result,
)
from ogk.platform.web.auth_guards import SessionPrincipal, require_session
from ogk.platform.web.pagination import DEFAULT_LIMIT, Cursor, CursorCodec, InvalidCursor, Limit
from ogk.platform.web.request_context import RequestContext, get_request_context
from ogk.shared.domain.value_objects import ParentScope

ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]
Context = Annotated[RequestContext, Depends(get_request_context)]


class PolicyPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: StrictInt = Field(ge=0)
    content: dict[str, Any]


def build_policy_router(services: PoliciesServices, cursors: CursorCodec) -> APIRouter:
    router = APIRouter(tags=["policies"])

    @router.get("/children/{child_id}/policy")
    def get_child_policy(child_id: uuid.UUID, principal: ParentSession) -> PolicyView:
        return policy_view(services.queries.child_policy(ParentScope(principal.user_id), child_id))

    @router.get("/children/{child_id}/policy/versions")
    def list_child_policy_versions(
        child_id: uuid.UUID,
        principal: ParentSession,
        limit: Limit = DEFAULT_LIMIT,
        cursor: Cursor = None,
    ) -> PolicyVersionPage:
        found, more = services.queries.child_policy_versions(
            ParentScope(principal.user_id),
            child_id,
            before=_decode(cursors, cursor),
            limit=limit,
        )
        next_cursor = cursors.encode({"v": found[-1].version.version}) if more and found else None
        return PolicyVersionPage(items=[policy_view(f) for f in found], next_cursor=next_cursor)

    @router.get("/children/{child_id}/policy/versions/{version}")
    def get_child_policy_version(
        child_id: uuid.UUID,
        version: Annotated[int, Path(ge=1)],
        principal: ParentSession,
    ) -> PolicyView:
        return policy_view(
            services.queries.child_policy_version(ParentScope(principal.user_id), child_id, version)
        )

    @router.post("/children/{child_id}/policy/versions", status_code=201)
    def publish_child_policy(
        child_id: uuid.UUID,
        body: PolicyPublishRequest,
        principal: ParentSession,
        context: Context,
    ) -> PolicyPublishResult:
        audit = context.audit_context(principal.user_id, "PARENT")
        published = services.publish_child.execute(
            ParentScope(principal.user_id),
            audit,
            child_id,
            expected_version=body.expected_version,
            content=body.content,
        )
        return publish_result(published)

    @router.get("/devices/{device_id}/policy")
    def get_device_policy(device_id: uuid.UUID, principal: ParentSession) -> DevicePolicyView:
        found = services.queries.device_policy(ParentScope(principal.user_id), device_id)
        return DevicePolicyView(
            device_id=found.device_id,
            source=policy_view(found.source),
            has_override=found.has_override,
            effective_revision=found.effective_revision,
            applied_effective_revision=found.applied_effective_revision,
        )

    @router.post("/devices/{device_id}/policy/versions", status_code=201)
    def publish_device_policy(
        device_id: uuid.UUID,
        body: PolicyPublishRequest,
        principal: ParentSession,
        context: Context,
    ) -> PolicyPublishResult:
        audit = context.audit_context(principal.user_id, "PARENT")
        published = services.publish_override.execute(
            ParentScope(principal.user_id),
            audit,
            device_id,
            expected_version=body.expected_version,
            content=body.content,
        )
        return publish_result(published)

    @router.delete("/devices/{device_id}/policy", status_code=204)
    def remove_device_override(
        device_id: uuid.UUID, principal: ParentSession, context: Context
    ) -> Response:
        audit = context.audit_context(principal.user_id, "PARENT")
        services.remove_override.execute(ParentScope(principal.user_id), audit, device_id)
        return Response(status_code=204)

    return router


def _decode(cursors: CursorCodec, cursor: str | None) -> int | None:
    if cursor is None:
        return None
    position = cursors.decode(cursor)
    value = position.get("v")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise InvalidCursor()
    return value
