"""SQL repository for the deletion tables (data-model.md §3.10 and §3.6; research R-89, R-93).

Every query is scoped to the household (``parent_id``) or to one request the caller has already
checked. The idempotency key is unique per household; a concurrent duplicate is reported as
``IdempotencyKeyTaken`` so the use case can answer with the stored request.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ogk.modules.privacy.application.repositories import IdempotencyKeyTaken
from ogk.modules.privacy.domain.deletion import (
    COMPLETED,
    CONFIRMED,
    DELIVERED,
    IN_PROGRESS,
    PENDING,
    UNCONFIRMABLE,
    DeletionRequest,
    DeletionScope,
    DeviceDeletionInstruction,
    InstructionMessage,
    Tombstone,
)
from ogk.modules.privacy.infrastructure.models import (
    DeletionInstructionRow,
    DeletionJournalStateRow,
    DeletionRequestRow,
    TombstoneRow,
)

_REQUEST_FIELDS = (
    "id",
    "parent_id",
    "child_id",
    "range_start",
    "range_end",
    "server_status",
    "created_at",
    "server_completed_at",
    "journal_seq",
)
_INSTRUCTION_FIELDS = (
    "id",
    "deletion_request_id",
    "device_id",
    "status",
    "delivered_at",
    "confirmed_at",
    "closed_at",
)
_TOMBSTONE_FIELDS = (
    "id",
    "deletion_request_id",
    "child_id",
    "range_start",
    "range_end",
    "end_local_date",
    "created_at",
    "end_day_cleared_at",
)


OPEN_STATUSES = (PENDING, DELIVERED)


def to_request(row: DeletionRequestRow) -> DeletionRequest:
    return DeletionRequest(
        scope=DeletionScope(row.scope), **{name: getattr(row, name) for name in _REQUEST_FIELDS}
    )


def to_instruction(row: DeletionInstructionRow) -> DeviceDeletionInstruction:
    return DeviceDeletionInstruction(**{name: getattr(row, name) for name in _INSTRUCTION_FIELDS})


def to_tombstone(row: TombstoneRow) -> Tombstone:
    return Tombstone(**{name: getattr(row, name) for name in _TOMBSTONE_FIELDS})


class SqlDeletionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(
        self,
        request: DeletionRequest,
        tombstone: Tombstone,
        instructions: Sequence[DeviceDeletionInstruction],
        *,
        idempotency_key: str | None,
        request_hash: bytes | None,
    ) -> None:
        self._session.add(
            DeletionRequestRow(
                **{name: getattr(request, name) for name in _REQUEST_FIELDS},
                scope=request.scope.value,
                requested_by_user_id=request.parent_id,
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
        self._session.add(
            TombstoneRow(**{name: getattr(tombstone, name) for name in _TOMBSTONE_FIELDS})
        )
        self._session.add_all(
            DeletionInstructionRow(**{name: getattr(i, name) for name in _INSTRUCTION_FIELDS})
            for i in instructions
        )
        self._session.flush()

    def by_idempotency_key(
        self, parent_id: uuid.UUID, key: str
    ) -> tuple[DeletionRequest, bytes | None] | None:
        row = self._session.scalars(
            select(DeletionRequestRow).where(
                DeletionRequestRow.parent_id == parent_id,
                DeletionRequestRow.idempotency_key == key,
            )
        ).first()
        return None if row is None else (to_request(row), row.request_hash)

    def get(self, parent_id: uuid.UUID, deletion_id: uuid.UUID) -> DeletionRequest | None:
        row = self._session.scalars(
            select(DeletionRequestRow).where(
                DeletionRequestRow.id == deletion_id, DeletionRequestRow.parent_id == parent_id
            )
        ).first()
        return None if row is None else to_request(row)

    def instructions(self, deletion_id: uuid.UUID) -> list[DeviceDeletionInstruction]:
        rows = self._session.scalars(
            select(DeletionInstructionRow)
            .where(DeletionInstructionRow.deletion_request_id == deletion_id)
            .order_by(DeletionInstructionRow.device_id)
        ).all()
        return [to_instruction(r) for r in rows]

    def page(
        self,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        *,
        after: tuple[dt.datetime, uuid.UUID] | None,
        limit: int,
    ) -> tuple[list[DeletionRequest], bool]:
        query = select(DeletionRequestRow).where(
            DeletionRequestRow.parent_id == parent_id, DeletionRequestRow.child_id == child_id
        )
        if after is not None:
            created_at, last_id = after
            query = query.where(
                or_(
                    DeletionRequestRow.created_at < created_at,
                    and_(
                        DeletionRequestRow.created_at == created_at,
                        DeletionRequestRow.id < last_id,
                    ),
                )
            )
        rows = self._session.scalars(
            query.order_by(
                DeletionRequestRow.created_at.desc(), DeletionRequestRow.id.desc()
            ).limit(limit + 1)
        ).all()
        return [to_request(r) for r in rows[:limit]], len(rows) > limit

    def record_journal_seq(self, deletion_id: uuid.UUID, seq: int) -> None:
        self._session.execute(
            update(DeletionRequestRow)
            .where(DeletionRequestRow.id == deletion_id)
            .values(journal_seq=seq)
        )
        self._session.execute(
            update(DeletionJournalStateRow)
            .where(DeletionJournalStateRow.id == 1)
            .values(applied_seq=func.max(DeletionJournalStateRow.applied_seq, seq))
        )

    def in_progress(self, limit: int) -> list[DeletionRequest]:
        rows = self._session.scalars(
            select(DeletionRequestRow)
            .where(DeletionRequestRow.server_status == IN_PROGRESS)
            .order_by(DeletionRequestRow.created_at, DeletionRequestRow.id)
            .limit(limit)
        ).all()
        return [to_request(r) for r in rows]

    def tombstone_of(self, deletion_id: uuid.UUID) -> Tombstone | None:
        row = self._session.scalars(
            select(TombstoneRow).where(TombstoneRow.deletion_request_id == deletion_id)
        ).first()
        return None if row is None else to_tombstone(row)

    def complete(self, deletion_id: uuid.UUID, now: dt.datetime) -> bool:
        result = self._session.execute(
            update(DeletionRequestRow)
            .where(
                DeletionRequestRow.id == deletion_id,
                DeletionRequestRow.server_status == IN_PROGRESS,
            )
            .values(server_status=COMPLETED, server_completed_at=now)
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]

    def open_day_ends(self, limit: int) -> list[tuple[Tombstone, uuid.UUID | None]]:
        rows = self._session.execute(
            select(TombstoneRow, DeletionRequestRow.parent_id)
            .outerjoin(
                DeletionRequestRow, DeletionRequestRow.id == TombstoneRow.deletion_request_id
            )
            .where(TombstoneRow.end_day_cleared_at.is_(None))
            .order_by(TombstoneRow.end_local_date, TombstoneRow.id)
            .limit(limit)
        ).all()
        return [(to_tombstone(row), parent_id) for row, parent_id in rows]

    def clear_day_end(self, tombstone_id: uuid.UUID, now: dt.datetime) -> bool:
        result = self._session.execute(
            update(TombstoneRow)
            .where(TombstoneRow.id == tombstone_id, TombstoneRow.end_day_cleared_at.is_(None))
            .values(end_day_cleared_at=now)
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]

    # ------------------------------------------------------------------ instructions (R-91)
    def open_messages(self, device_id: uuid.UUID) -> list[InstructionMessage]:
        rows = self._session.execute(
            select(
                DeletionInstructionRow.id,
                DeletionRequestRow.id,
                DeletionRequestRow.child_id,
                DeletionRequestRow.scope,
                TombstoneRow.range_start,
                TombstoneRow.range_end,
            )
            .join(
                DeletionRequestRow,
                DeletionRequestRow.id == DeletionInstructionRow.deletion_request_id,
            )
            .join(TombstoneRow, TombstoneRow.deletion_request_id == DeletionRequestRow.id)
            .where(
                DeletionInstructionRow.device_id == device_id,
                DeletionInstructionRow.status.in_(OPEN_STATUSES),
            )
            .order_by(DeletionRequestRow.created_at, DeletionInstructionRow.id)
        ).all()
        return [InstructionMessage(*row) for row in rows]

    def mark_delivered(
        self, device_id: uuid.UUID, instruction_ids: Sequence[uuid.UUID], now: dt.datetime
    ) -> int:
        if not instruction_ids:
            return 0
        result = self._session.execute(
            update(DeletionInstructionRow)
            .where(
                DeletionInstructionRow.device_id == device_id,
                DeletionInstructionRow.id.in_(list(instruction_ids)),
                DeletionInstructionRow.status == PENDING,
            )
            .values(status=DELIVERED, delivered_at=now)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    def device_instruction(
        self, device_id: uuid.UUID, instruction_id: uuid.UUID
    ) -> DeviceDeletionInstruction | None:
        row = self._session.scalar(
            select(DeletionInstructionRow).where(
                DeletionInstructionRow.id == instruction_id,
                DeletionInstructionRow.device_id == device_id,
            )
        )
        return None if row is None else to_instruction(row)

    def confirm(self, instruction_id: uuid.UUID, now: dt.datetime) -> bool:
        result = self._session.execute(
            update(DeletionInstructionRow)
            .where(
                DeletionInstructionRow.id == instruction_id,
                DeletionInstructionRow.status.in_(OPEN_STATUSES),
            )
            .values(status=CONFIRMED, confirmed_at=now, closed_at=now)
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]

    def close_open(self, device_id: uuid.UUID, now: dt.datetime) -> int:
        result = self._session.execute(
            update(DeletionInstructionRow)
            .where(
                DeletionInstructionRow.device_id == device_id,
                DeletionInstructionRow.status.in_(OPEN_STATUSES),
            )
            .values(status=UNCONFIRMABLE, closed_at=now)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    def scope_of(self, instruction_id: uuid.UUID) -> str | None:
        return self._session.scalar(
            select(DeletionRequestRow.scope)
            .join(
                DeletionInstructionRow,
                DeletionInstructionRow.deletion_request_id == DeletionRequestRow.id,
            )
            .where(DeletionInstructionRow.id == instruction_id)
        )

    def stale_child_devices(self, before: dt.datetime, limit: int) -> list[uuid.UUID]:
        rows = self._session.scalars(
            select(DeletionInstructionRow.device_id)
            .join(
                DeletionRequestRow,
                DeletionRequestRow.id == DeletionInstructionRow.deletion_request_id,
            )
            .where(
                DeletionRequestRow.scope == DeletionScope.CHILD.value,
                DeletionRequestRow.created_at < before,
                DeletionInstructionRow.status.in_(OPEN_STATUSES),
            )
            .order_by(DeletionRequestRow.created_at, DeletionInstructionRow.device_id)
            .limit(limit)
        )
        return list(rows)

    def child_deletion_finished(self, child_id: uuid.UUID) -> bool:
        unfinished = self._session.scalar(
            select(func.count())
            .select_from(DeletionRequestRow)
            .where(
                DeletionRequestRow.child_id == child_id,
                DeletionRequestRow.scope == DeletionScope.CHILD.value,
                DeletionRequestRow.server_status != COMPLETED,
            )
        )
        return not unfinished

    def delete_tombstones_before(self, cutoff: dt.datetime, limit: int) -> int:
        ids = select(TombstoneRow.id).where(TombstoneRow.range_end < cutoff).limit(limit)
        result = self._session.execute(delete(TombstoneRow).where(TombstoneRow.id.in_(ids)))
        return int(result.rowcount)  # type: ignore[attr-defined]

    def delete_retired_requests(self, cutoff: dt.datetime, limit: int) -> int:
        instructions = DeletionInstructionRow
        still_open_or_recent = select(instructions.id).where(
            instructions.deletion_request_id == DeletionRequestRow.id,
            or_(instructions.closed_at.is_(None), instructions.closed_at >= cutoff),
        )
        ids = (
            select(DeletionRequestRow.id)
            .where(
                DeletionRequestRow.server_status == COMPLETED,
                DeletionRequestRow.server_completed_at < cutoff,
                ~still_open_or_recent.exists(),
            )
            .limit(limit)
        )
        result = self._session.execute(
            delete(DeletionRequestRow).where(DeletionRequestRow.id.in_(ids))
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    def exists(self, deletion_id: uuid.UUID) -> bool:
        return self._session.get(DeletionRequestRow, deletion_id) is not None

    def applied_seq(self) -> int:
        value = self._session.scalar(
            select(DeletionJournalStateRow.applied_seq).where(DeletionJournalStateRow.id == 1)
        )
        return int(value or 0)

    def raise_applied_seq(self, seq: int) -> None:
        self._session.execute(
            update(DeletionJournalStateRow)
            .where(DeletionJournalStateRow.id == 1)
            .values(applied_seq=func.max(DeletionJournalStateRow.applied_seq, seq))
        )

    def in_progress_count(self) -> int:
        return int(
            self._session.scalar(
                select(func.count())
                .select_from(DeletionRequestRow)
                .where(DeletionRequestRow.server_status == IN_PROGRESS)
            )
            or 0
        )

    def unjournaled(self, limit: int) -> list[tuple[DeletionRequest, dt.date]]:
        rows = self._session.execute(
            select(DeletionRequestRow, TombstoneRow.end_local_date)
            .outerjoin(TombstoneRow, TombstoneRow.deletion_request_id == DeletionRequestRow.id)
            .where(DeletionRequestRow.journal_seq.is_(None))
            .order_by(DeletionRequestRow.created_at, DeletionRequestRow.id)
            .limit(limit)
        ).all()
        return [(to_request(row), end or row.created_at.date()) for row, end in rows]
