"""SQL repository of child requests (tasks T207; data-model.md §3.8; research R-99).

The pending-cap count uses the partial index ``ix_child_requests_pending_cap`` and the one
expiry boundary (``created_at > now - 30 d``, analysis H2). A unique-key conflict on
``(device_id, idempotency_key)`` is raised as ``IdempotencyKeyTaken`` so the use case can answer
with the stored request (analysis H4).
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ogk.modules.child_requests.application.repositories import IdempotencyKeyTaken
from ogk.modules.child_requests.domain.request import (
    EXPIRY,
    ChildRequest,
    RequestStatus,
    live_after,
)
from ogk.modules.child_requests.infrastructure.models import ChildRequestRow

_FIELDS = (
    "id",
    "parent_id",
    "child_id",
    "device_id",
    "type",
    "domain",
    "executable",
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

    def get(self, request_id: uuid.UUID) -> ChildRequest | None:
        row = self._session.get(ChildRequestRow, request_id)
        return None if row is None else to_request(row)

    def page(
        self,
        *,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        status: str | None,
        now: dt.datetime,
        after: tuple[dt.datetime, uuid.UUID] | None,
        limit: int,
    ) -> tuple[list[ChildRequest], bool]:
        query = select(ChildRequestRow).where(
            ChildRequestRow.parent_id == parent_id, ChildRequestRow.child_id == child_id
        )
        if status is not None:
            query = query.where(_shown_as(status, now))
        if after is not None:
            created_at, last_id = after
            query = query.where(
                or_(
                    ChildRequestRow.created_at < created_at,
                    and_(ChildRequestRow.created_at == created_at, ChildRequestRow.id < last_id),
                )
            )
        rows = self._session.scalars(
            query.order_by(ChildRequestRow.created_at.desc(), ChildRequestRow.id.desc()).limit(
                limit + 1
            )
        ).all()
        return [to_request(r) for r in rows[:limit]], len(rows) > limit

    def decide(
        self,
        request_id: uuid.UUID,
        *,
        status: str,
        by: uuid.UUID,
        note: str | None,
        now: dt.datetime,
    ) -> bool:
        moved = self._session.execute(
            update(ChildRequestRow)
            .where(
                ChildRequestRow.id == request_id,
                ChildRequestRow.status == RequestStatus.PENDING.value,
                ChildRequestRow.created_at > live_after(now),
            )
            .values(status=status, decided_at=now, decided_by_user_id=by, decision_note=note)
            .execution_options(synchronize_session=False)
        )
        return bool(moved.rowcount)  # type: ignore[attr-defined]

    def expire_overdue(self, cutoff: dt.datetime, limit: int) -> int:
        due = self._session.execute(
            select(ChildRequestRow.id, ChildRequestRow.created_at)
            .where(
                ChildRequestRow.status == RequestStatus.PENDING.value,
                ChildRequestRow.created_at <= cutoff,
            )
            .order_by(ChildRequestRow.created_at, ChildRequestRow.id)
            .limit(limit)
        ).all()
        changed = 0
        for request_id, created_at in due:
            result = self._session.execute(
                update(ChildRequestRow)
                .where(
                    ChildRequestRow.id == request_id,
                    ChildRequestRow.status == RequestStatus.PENDING.value,
                )
                .values(status=RequestStatus.EXPIRED.value, decided_at=created_at + EXPIRY)
                .execution_options(synchronize_session=False)
            )
            changed += result.rowcount  # type: ignore[attr-defined]
        return changed


def _shown_as(status: str, now: dt.datetime) -> ColumnElement[bool]:
    """The rows whose derived status at ``now`` is ``status`` (one expiry rule, analysis H2)."""
    pending = ChildRequestRow.status == RequestStatus.PENDING.value
    live = ChildRequestRow.created_at > live_after(now)
    if status == RequestStatus.PENDING:
        return and_(pending, live)
    if status == RequestStatus.EXPIRED:
        return or_(ChildRequestRow.status == status, and_(pending, ~live))
    return ChildRequestRow.status == status
