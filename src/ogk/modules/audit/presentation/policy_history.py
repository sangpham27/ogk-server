"""``GET /children/{child_id}/policy-history`` (tasks T174; US7.1 - US7.4; FR-122, SC-030;
Contract Pack v1.6.0 ``listPolicyHistory``; research R-81, R-82).

A parent session only (an admin session is 403, a child-view token 401). The child must be this
household's and ``device_id``, when given, one of the child's devices in any status, or one its
records name after a purge; otherwise 404. Newest first with ``limit`` and ``cursor``. The
response models and the record mapping are shared with the child view
(``child_view.py``), so both readers return the same records, order and content, source
addresses included. Read-only: nothing is written or audited.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends

from ogk.modules.audit.application.policy_history import HistoryItem, PolicyHistory
from ogk.platform.web.auth_guards import SessionPrincipal, require_session
from ogk.platform.web.pagination import DEFAULT_LIMIT, Cursor, CursorCodec, InvalidCursor, Limit
from ogk.platform.web.responses import ResponseBody, Timestamp
from ogk.platform.web.timestamps import api_timestamp

ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]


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


def to_record(item: HistoryItem) -> PolicyAuditRecord:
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
            "source_ip": item.source_ip,
            "previous_value": item.previous_value,
            "new_value": item.new_value,
        }
    )


def to_page(items: list[HistoryItem], more: bool, cursors: CursorCodec) -> PolicyAuditPage:
    next_cursor = cursors.encode({"s": items[-1].seq}) if more and items else None
    return PolicyAuditPage(items=[to_record(i) for i in items], next_cursor=next_cursor)


def decode_cursor(cursors: CursorCodec, cursor: str | None) -> int | None:
    if cursor is None:
        return None
    value = cursors.decode(cursor).get("s")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise InvalidCursor()
    return value


def build_policy_history_router(history: PolicyHistory, cursors: CursorCodec) -> APIRouter:
    router = APIRouter(tags=["audit"])

    @router.get("/children/{child_id}/policy-history")
    def list_policy_history(
        child_id: uuid.UUID,
        principal: ParentSession,
        device_id: uuid.UUID | None = None,
        limit: Limit = DEFAULT_LIMIT,
        cursor: Cursor = None,
    ) -> PolicyAuditPage:
        items, more = history.parent_page(
            principal.user_id,
            child_id,
            device_id=device_id,
            before_seq=decode_cursor(cursors, cursor),
            limit=limit,
        )
        return to_page(items, more, cursors)

    return router
