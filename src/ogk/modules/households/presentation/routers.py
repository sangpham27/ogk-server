"""Households HTTP routes: ``/children`` and ``/children/{child_id}`` (T075; FR-012, FR-013).

Requests with fields beyond the minimal profile are rejected (FR-013). Another household's child
is answered exactly like a missing one (404, NFR-004).
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel, ConfigDict, Field

from ogk.modules.households.application.services import HouseholdsServices
from ogk.modules.households.domain import child as domain
from ogk.modules.households.domain.child import AgeBand, ChildChanges
from ogk.modules.households.presentation.responses import Child, ChildPage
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
from ogk.platform.web.timestamps import api_timestamp
from ogk.shared.domain.value_objects import ParentScope

ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]
Context = Annotated[RequestContext, Depends(get_request_context)]


class ChildCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(min_length=1, max_length=64)
    age_band: AgeBand
    time_zone: str = Field(max_length=64)


class ChildUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    age_band: AgeBand | None = None
    time_zone: str | None = Field(default=None, max_length=64)
    version: int = Field(ge=1)


def child_view(child: domain.Child) -> Child:
    return Child(
        id=child.id,
        display_name=child.display_name,
        age_band=child.age_band,
        time_zone=child.time_zone.name,
        version=child.version,
        created_at=api_timestamp(child.created_at),
    )


def build_children_router(services: HouseholdsServices, cursors: CursorCodec) -> APIRouter:
    router = APIRouter(prefix="/children", tags=["children"])

    @router.get("")
    def list_children(
        principal: ParentSession, limit: Limit = DEFAULT_LIMIT, cursor: Cursor = None
    ) -> ChildPage:
        scope = ParentScope(principal.user_id)
        children, more = services.list_children.execute(
            scope, after=_decode(cursors, cursor), limit=limit
        )
        last = children[-1] if children else None
        next_cursor = (
            cursors.encode({"c": last.created_at.isoformat(), "i": str(last.id)})
            if more and last
            else None
        )
        return ChildPage.model_validate(
            {"items": [child_view(c) for c in children], "next_cursor": next_cursor}
        )

    @router.post("", status_code=201)
    def create_child(
        body: ChildCreate,
        principal: ParentSession,
        response: Response,
        context: Context,
        idempotency_key: Annotated[str | None, Header(alias=HEADER)] = None,
    ) -> Child:
        key = parse_key(idempotency_key)
        digest = request_hash(body.model_dump(mode="json"))
        created = services.create_child.execute(
            ParentScope(principal.user_id),
            context.audit_context(principal.user_id, "PARENT"),
            display_name=body.display_name,
            age_band=body.age_band.value,
            time_zone=body.time_zone,
            idempotency_key=key,
            request_hash=digest,
        )
        if created.replay_of is not None:
            check_replay(created.replay_of, digest)
            response.status_code = 200
            response.headers[REPLAY_HEADER] = "true"
        return child_view(created.child)

    @router.get("/{child_id}")
    def get_child(child_id: uuid.UUID, principal: ParentSession) -> Child:
        return child_view(services.get_child.execute(ParentScope(principal.user_id), child_id))

    @router.patch("/{child_id}")
    def update_child(
        child_id: uuid.UUID, body: ChildUpdate, principal: ParentSession, context: Context
    ) -> Child:
        changes = ChildChanges(
            display_name=body.display_name,
            age_band=None if body.age_band is None else body.age_band.value,
            time_zone=body.time_zone,
        )
        child = services.update_child.execute(
            ParentScope(principal.user_id),
            context.audit_context(principal.user_id, "PARENT"),
            child_id,
            changes,
            version=body.version,
        )
        return child_view(child)

    return router


def _decode(cursors: CursorCodec, cursor: str | None) -> tuple[dt.datetime, uuid.UUID] | None:
    if cursor is None:
        return None
    position = cursors.decode(cursor)
    try:
        return dt.datetime.fromisoformat(position["c"]), uuid.UUID(position["i"])
    except (KeyError, TypeError, ValueError):
        raise InvalidCursor() from None
