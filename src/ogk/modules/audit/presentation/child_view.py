"""``GET /child-view/policy-history`` (tasks T333; contract tags ``child-view``, ``audit``).

A child-view token only (a parent session or a device token is 401); the token alone decides
the child, so no parameter can reach another child. ``limit`` and ``cursor`` paginate, newest
first; ``source_ip`` is always ``null`` (G-4). Read-only: nothing is written or audited.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends

from ogk.modules.audit.application.policy_history import ChildHistoryItem, ChildPolicyHistory
from ogk.platform.web.auth_guards import ChildViewPrincipal, require_child_view
from ogk.platform.web.pagination import DEFAULT_LIMIT, Cursor, CursorCodec, InvalidCursor, Limit
from ogk.platform.web.responses import ResponseBody, Timestamp
from ogk.platform.web.timestamps import api_timestamp

ChildViewBearer = Annotated[ChildViewPrincipal, Depends(require_child_view)]


class PolicyAuditRecord(ResponseBody):
    id: uuid.UUID
    action: Literal[
        "POLICY_CREATED",
        "POLICY_PUBLISHED",
        "OVERRIDE_CREATED",
        "OVERRIDE_REMOVED",
        "DATASET_CHANGED",
    ]
    policy_id: uuid.UUID
    device_id: uuid.UUID | None
    policy_version: int | None
    actor_user_id: uuid.UUID | None
    actor_role: Literal["PARENT", "ADMIN", "SYSTEM"]
    occurred_at: Timestamp
    source_ip: str | None
    previous_value: dict[str, Any] | None
    new_value: dict[str, Any] | None


class PolicyAuditPage(ResponseBody):
    items: list[PolicyAuditRecord]
    next_cursor: str | None


def _record(item: ChildHistoryItem) -> PolicyAuditRecord:
    return PolicyAuditRecord.model_validate(
        {
            "id": item.id,
            "action": item.action,
            "policy_id": item.policy_id,
            "device_id": item.device_id,
            "policy_version": item.policy_version,
            "actor_user_id": item.actor_user_id,
            "actor_role": item.actor_role,
            "occurred_at": api_timestamp(item.occurred_at.value),
            "source_ip": None,  # never shown in the child view (G-4)
            "previous_value": item.previous_value,
            "new_value": item.new_value,
        }
    )


def build_child_view_history_router(history: ChildPolicyHistory, cursors: CursorCodec) -> APIRouter:
    router = APIRouter(tags=["child-view", "audit"])

    @router.get("/child-view/policy-history")
    def child_view_policy_history(
        principal: ChildViewBearer, limit: Limit = DEFAULT_LIMIT, cursor: Cursor = None
    ) -> PolicyAuditPage:
        items, more = history.page(
            principal.parent_id,
            principal.child_id,
            before_seq=_decode(cursors, cursor),
            limit=limit,
        )
        next_cursor = cursors.encode({"s": items[-1].seq}) if more and items else None
        return PolicyAuditPage(items=[_record(i) for i in items], next_cursor=next_cursor)

    return router


def _decode(cursors: CursorCodec, cursor: str | None) -> int | None:
    if cursor is None:
        return None
    value = cursors.decode(cursor).get("s")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise InvalidCursor()
    return value
