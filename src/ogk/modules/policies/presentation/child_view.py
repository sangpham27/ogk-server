"""``GET /child-view/policy`` (tasks T333; US3.23; FR-011, FR-031).

A child-view token only (a parent session or a device token is 401). The token alone decides
the child and the device: the route takes no parameter that could point elsewhere. Read-only.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from ogk.modules.policies.application.child_view import ChildViewer
from ogk.modules.policies.application.services import PoliciesServices
from ogk.modules.policies.presentation.responses import PolicyView, policy_view
from ogk.platform.web.auth_guards import ChildViewPrincipal, require_child_view

ChildViewBearer = Annotated[ChildViewPrincipal, Depends(require_child_view)]


def build_child_view_policy_router(services: PoliciesServices) -> APIRouter:
    router = APIRouter(tags=["child-view"])

    @router.get("/child-view/policy")
    def child_view_policy(principal: ChildViewBearer) -> PolicyView:
        viewer = ChildViewer(
            child_id=principal.child_id,
            device_id=principal.device_id,
            parent_id=principal.parent_id,
        )
        return policy_view(services.child_view.execute(viewer))

    return router
