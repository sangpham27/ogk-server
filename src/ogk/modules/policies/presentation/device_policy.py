"""``GET /device/policy`` (tasks T314; US3.10, US3.12; FR-044; R-42; agent-sync-protocol §5).

A device access token only: the token names the device, and the route takes no parameter that
could name another. 200 is the ``SignedPolicy`` envelope (base64 of the canonical document bytes
and of the Ed25519 signature) with ``ETag: "rev-<n>"``; ``If-None-Match`` naming the current tag
is 304 with the same ETag and no body.
"""

from __future__ import annotations

import base64
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel

from ogk.modules.policies.application.services import PoliciesServices
from ogk.modules.policies.application.signed_policy import NotModified, PolicyFetcher
from ogk.platform.web.auth_guards import DevicePrincipal, require_device

DeviceBearer = Annotated[DevicePrincipal, Depends(require_device)]


class SignedPolicy(BaseModel):
    document: str
    signature: str
    signing_key_id: str
    effective_revision: int


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def build_device_policy_router(services: PoliciesServices) -> APIRouter:
    router = APIRouter(tags=["device"])

    @router.get(
        "/device/policy",
        response_model=SignedPolicy,
        responses={304: {"description": "Unchanged"}},
    )
    def device_policy(
        principal: DeviceBearer,
        response: Response,
        if_none_match: Annotated[str | None, Header()] = None,
    ) -> SignedPolicy | Response:
        fetcher = PolicyFetcher(
            device_id=principal.device_id,
            child_id=principal.child_id,
            parent_id=principal.parent_id,
        )
        result = services.signed_policy.execute(fetcher, if_none_match=if_none_match)
        if isinstance(result, NotModified):
            return Response(status_code=304, headers={"ETag": result.etag})
        response.headers["ETag"] = result.etag
        return SignedPolicy(
            document=_b64(result.document),
            signature=_b64(result.signature),
            signing_key_id=result.signing_key_id,
            effective_revision=result.effective_revision,
        )

    return router
