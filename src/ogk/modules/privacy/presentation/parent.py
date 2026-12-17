"""Privacy HTTP routes for parents (T189; FR-079, FR-080, FR-126, FR-128; Contract Pack v1.7.0
``requestActivityDeletion``, ``listActivityDeletions``, ``getActivityDeletion``).

The body is ``{range_start?, range_end?}`` only (extra fields 422). The request hash covers the
child and the range, so an ``Idempotency-Key`` reused for another child or range is 422
``IDEMPOTENCY_KEY_REUSED``. The client address is required before the use case runs (503,
nothing written).
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict

from ogk.modules.privacy.application.read import DeletionView, read_view
from ogk.modules.privacy.application.services import PrivacyServices
from ogk.modules.privacy.presentation.responses import DeletionRequest, DeletionRequestPage
from ogk.platform.web.auth_guards import SessionPrincipal, require_session
from ogk.platform.web.idempotency import (
    HEADER,
    REPLAY_HEADER,
    check_replay,
    parse_key,
    request_hash,
)
from ogk.platform.web.pagination import DEFAULT_LIMIT, Cursor, CursorCodec, InvalidCursor, Limit
from ogk.platform.web.request_context import RequestContext, get_request_context
from ogk.platform.web.timestamps import api_timestamp, optional_timestamp
from ogk.shared.domain.value_objects import ParentScope

ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]
Context = Annotated[RequestContext, Depends(get_request_context)]


class DeletionRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    range_start: AwareDatetime | None = None
    range_end: AwareDatetime | None = None


def deletion_view(found: DeletionView) -> DeletionRequest:
    request = found.request
    return DeletionRequest.model_validate(
        {
            "id": request.id,
            "child_id": request.child_id,
            "range_start": optional_timestamp(request.range_start),
            "range_end": optional_timestamp(request.range_end),
            "server_status": request.server_status,
            "server_completed_at": optional_timestamp(request.server_completed_at),
            "devices": [
                {
                    "device_id": i.device_id,
                    "status": i.status,
                    "confirmed_at": optional_timestamp(i.confirmed_at),
                }
                for i in found.instructions
            ],
            "created_at": api_timestamp(request.created_at),
        }
    )


def build_privacy_router(services: PrivacyServices, cursors: CursorCodec) -> APIRouter:
    router = APIRouter(tags=["privacy"])

    @router.delete("/children/{child_id}", status_code=202)
    def delete_child(
        child_id: uuid.UUID, principal: ParentSession, context: Context
    ) -> DeletionRequest:
        """FR-079a, R-92: the client address first (503), then one transaction; a repeat 404."""
        audit = context.audit_context(principal.user_id, "PARENT")
        request = services.delete_child.execute(ParentScope(principal.user_id), audit, child_id)
        return deletion_view(read_view(services.ctx, request))

    @router.post("/children/{child_id}/activity-deletions", status_code=202)
    def request_activity_deletion(
        child_id: uuid.UUID,
        body: DeletionRequestCreate,
        *,
        principal: ParentSession,
        response: Response,
        context: Context,
        idempotency_key: Annotated[str | None, Header(alias=HEADER)] = None,
    ) -> DeletionRequest:
        key = parse_key(idempotency_key)
        digest = request_hash(
            {
                "child_id": str(child_id),
                "range_start": optional_timestamp(body.range_start),
                "range_end": optional_timestamp(body.range_end),
            }
        )
        requested = services.request_activity_deletion.execute(
            ParentScope(principal.user_id),
            context.audit_context(principal.user_id, "PARENT"),
            child_id,
            body.range_start,
            body.range_end,
            idempotency_key=key,
            request_hash=digest,
        )
        if requested.replay_of is not None:
            check_replay(requested.replay_of, digest)
            response.status_code = 200
            response.headers[REPLAY_HEADER] = "true"
        return deletion_view(read_view(services.ctx, requested.request))

    @router.get("/children/{child_id}/activity-deletions")
    def list_activity_deletions(
        child_id: uuid.UUID,
        principal: ParentSession,
        limit: Limit = DEFAULT_LIMIT,
        cursor: Cursor = None,
    ) -> DeletionRequestPage:
        items, more = services.list_deletions.execute(
            ParentScope(principal.user_id), child_id, after=_decode(cursors, cursor), limit=limit
        )
        last = items[-1].request if items else None
        next_cursor = (
            cursors.encode({"c": last.created_at.isoformat(), "i": str(last.id)})
            if more and last
            else None
        )
        return DeletionRequestPage(items=[deletion_view(i) for i in items], next_cursor=next_cursor)

    @router.get("/activity-deletions/{deletion_id}")
    def get_activity_deletion(deletion_id: uuid.UUID, principal: ParentSession) -> DeletionRequest:
        return deletion_view(
            services.read_deletion.execute(ParentScope(principal.user_id), deletion_id)
        )

    return router


def _decode(cursors: CursorCodec, cursor: str | None) -> tuple[dt.datetime, uuid.UUID] | None:
    if cursor is None:
        return None
    position = cursors.decode(cursor)
    try:
        return dt.datetime.fromisoformat(position["c"]), uuid.UUID(position["i"])
    except (KeyError, TypeError, ValueError):
        raise InvalidCursor() from None
