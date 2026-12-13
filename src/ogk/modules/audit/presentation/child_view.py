"""``GET /child-view/policy-history`` (tasks T333, T174; contract tags ``child-view``, ``audit``;
Contract Pack v1.6.0 ``childViewPolicyHistory``).

A child-view token only (a parent session or a device token is 401); the token alone decides
the child, so no parameter can reach another child. ``limit`` and ``cursor`` paginate, newest
first. The records, order and content are the parent's (``policy_history.py``), the source
address included (brief F4 + NT5; a ``SYSTEM`` record has none); only an ``ADMIN`` actor's id
is null here. Read-only: nothing is written or audited.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from ogk.modules.audit.application.policy_history import PolicyHistory
from ogk.modules.audit.presentation.policy_history import (
    PolicyAuditPage,
    decode_cursor,
    to_page,
)
from ogk.platform.web.auth_guards import ChildViewPrincipal, require_child_view
from ogk.platform.web.pagination import DEFAULT_LIMIT, Cursor, CursorCodec, Limit

ChildViewBearer = Annotated[ChildViewPrincipal, Depends(require_child_view)]


def build_child_view_history_router(history: PolicyHistory, cursors: CursorCodec) -> APIRouter:
    router = APIRouter(tags=["child-view", "audit"])

    @router.get("/child-view/policy-history")
    def child_view_policy_history(
        principal: ChildViewBearer, limit: Limit = DEFAULT_LIMIT, cursor: Cursor = None
    ) -> PolicyAuditPage:
        items, more = history.page(
            principal.parent_id,
            principal.child_id,
            before_seq=decode_cursor(cursors, cursor),
            limit=limit,
            viewer="CHILD",
        )
        return to_page(items, more, cursors)

    return router
