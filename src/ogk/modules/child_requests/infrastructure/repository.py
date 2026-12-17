"""SQL repository of child requests (tasks T207; data-model.md §3.8; research R-99).

The pending-cap count uses the partial index ``ix_child_requests_pending_cap`` and the one
expiry boundary (``created_at > now - 30 d``, analysis H2). A unique-key conflict on
``(device_id, idempotency_key)`` is raised as ``IdempotencyKeyTaken`` so the use case can answer
with the stored request (analysis H4).
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ogk.modules.child_requests.application.repositories import IdempotencyKeyTaken
from ogk.modules.child_requests.domain.request import ChildRequest, RequestStatus, live_after
from ogk.modules.child_requests.infrastructure.models import ChildRequestRow

_FIELDS = (
    "id",
    "parent_id",
    "child_id",
    "device_id",
    "type",
    "domain",
    "status",
    "created_at",
    "decided_by_user_id",
    "decided_at",
    "decision_note",
)


def to_request(row: ChildRequestRow) -> ChildRequest:
    return ChildRequest(**{name: getattr(row, name) for name in _FIELDS})


class SqlRequestRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(
        self, request: ChildRequest, *, idempotency_key: str | None, request_hash: bytes | None
    ) -> None:
        self._session.add(
            ChildRequestRow(
                **{name: getattr(request, name) for name in _FIELDS},
                idempotency_key=idempotency_key,
                request_hash=request_hash,
            )
        )
        try:
            self._session.flush()
        except IntegrityError as exc:
            if idempotency_key is not None and "idempotency_key" in str(exc.orig):
                raise IdempotencyKeyTaken() from None
            raise

    def live_pending_count(self, device_id: uuid.UUID, kind: str, now: dt.datetime) -> int:
        count = self._session.scalar(
            select(func.count())
            .select_from(ChildRequestRow)
            .where(
                ChildRequestRow.device_id == device_id,
                ChildRequestRow.type == kind,
                ChildRequestRow.status == RequestStatus.PENDING.value,
                ChildRequestRow.created_at > live_after(now),
            )
        )
        return int(count or 0)

    def by_idempotency_key(
        self, device_id: uuid.UUID, key: str
    ) -> tuple[ChildRequest, bytes | None] | None:
        row = self._session.scalars(
            select(ChildRequestRow).where(
                ChildRequestRow.device_id == device_id, ChildRequestRow.idempotency_key == key
            )
        ).first()
        return None if row is None else (to_request(row), row.request_hash)
