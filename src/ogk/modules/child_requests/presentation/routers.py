"""Child-request HTTP routes for parents (tasks T208, T437; Contract Pack v1.8.0
``listChildRequests``, ``getChildRequest``, ``approveChildRequest``, ``rejectChildRequest``;
research R-100, R-102).

A parent session only (an administrator session is 403, a child-view token or a device token
401). Another household's child or request, and a deleted child, are 404 (NFR-004). A decision
needs the CSRF token and the client address (503 before anything is written); its body is
optional and holds only ``note``.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict

from ogk.modules.child_requests.application.reads import PageQuery
from ogk.modules.child_requests.application.services import ChildRequestsServices
from ogk.modules.child_requests.presentation.responses import (
    ChildRequest,
    ChildRequestPage,
    decode_cursor,
    page_view,
    request_view,
)
from ogk.platform.web.auth_guards import SessionPrincipal, require_session
from ogk.platform.web.pagination import DEFAULT_LIMIT, Cursor, CursorCodec, Limit
from ogk.platform.web.request_context import RequestContext, get_request_context
from ogk.shared.domain.value_objects import ParentScope

ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]
Context = Annotated[RequestContext, Depends(get_request_context)]
StatusFilter = Annotated[Literal["PENDING", "APPROVED", "REJECTED", "EXPIRED"] | None, Query()]


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = None


def build_child_requests_router(services: ChildRequestsServices, cursors: CursorCodec) -> APIRouter:
    router = APIRouter(tags=["child-requests"])

    @router.get("/children/{child_id}/requests")
    def list_child_requests(
        child_id: uuid.UUID,
        principal: ParentSession,
        status: StatusFilter = None,
        limit: Limit = DEFAULT_LIMIT,
        cursor: Cursor = None,
    ) -> ChildRequestPage:
        items, more = services.list_requests.execute(
            ParentScope(principal.user_id),
            child_id,
            PageQuery(status=status, after=decode_cursor(cursors, cursor), limit=limit),
        )
        return page_view(items, more, cursors)

    @router.get("/child-requests/{request_id}")
    def get_child_request(request_id: uuid.UUID, principal: ParentSession) -> ChildRequest:
        return request_view(
            services.get_request.execute(ParentScope(principal.user_id), request_id)
        )

    @router.post("/child-requests/{request_id}/approve")
    def approve_child_request(
        request_id: uuid.UUID,
        principal: ParentSession,
        context: Context,
        body: DecisionRequest | None = None,
    ) -> ChildRequest:
        audit = context.audit_context(principal.user_id, "PARENT")
        note = None if body is None else body.note
        return request_view(
            services.approve.execute(ParentScope(principal.user_id), audit, request_id, note)
        )

    @router.post("/child-requests/{request_id}/reject")
    def reject_child_request(
        request_id: uuid.UUID,
        principal: ParentSession,
        context: Context,
        body: DecisionRequest | None = None,
    ) -> ChildRequest:
        audit = context.audit_context(principal.user_id, "PARENT")
        note = None if body is None else body.note
        return request_view(
            services.reject.execute(ParentScope(principal.user_id), audit, request_id, note)
        )

    return router
