"""``POST /child-view/requests`` (task T207; Contract Pack v1.8.0 ``childViewCreateRequest``;
research R-99).

A child-view token only (a parent session or a device token is 401). The token decides the
child and the originating device; the body is ``type`` and, for a website report only,
``domain`` (any other field 422). The request hash covers the body, so an ``Idempotency-Key``
reused with another body is 422 ``IDEMPOTENCY_KEY_REUSED``.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel, ConfigDict

from ogk.modules.child_requests.application.services import ChildRequestsServices
from ogk.modules.child_requests.application.submit import Requester
from ogk.modules.child_requests.presentation.responses import ChildRequest, request_view
from ogk.platform.web.auth_guards import ChildViewPrincipal, require_child_view
from ogk.platform.web.idempotency import (
    HEADER,
    REPLAY_HEADER,
    check_replay,
    parse_key,
    request_hash,
)

ChildViewBearer = Annotated[ChildViewPrincipal, Depends(require_child_view)]


class ChildRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["ADDITIONAL_TIME", "BLOCKED_SITE"]
    domain: str | None = None


def build_child_view_requests_router(services: ChildRequestsServices) -> APIRouter:
    router = APIRouter(tags=["child-view", "child-requests"])

    @router.post("/child-view/requests", status_code=201)
    def child_view_create_request(
        body: ChildRequestCreate,
        *,
        principal: ChildViewBearer,
        response: Response,
        idempotency_key: Annotated[str | None, Header(alias=HEADER)] = None,
    ) -> ChildRequest:
        key = parse_key(idempotency_key)
        digest = request_hash(body.model_dump(exclude_none=True))
        submitted = services.submit.execute(
            Requester(
                parent_id=principal.parent_id,
                child_id=principal.child_id,
                device_id=principal.device_id,
            ),
            body.type,
            body.domain,
            idempotency_key=key,
            request_hash=digest,
        )
        if submitted.replay_of is not None:
            check_replay(submitted.replay_of, digest)
            response.status_code = 200
            response.headers[REPLAY_HEADER] = "true"
        return request_view(submitted.request)

    return router
