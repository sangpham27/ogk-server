"""SQL repository for ``remote_commands`` (data-model.md §3.7; research R-69, R-70).

Every query is scoped to the household (``parent_id``) or to one device the caller has already
checked. The idempotency key is unique per issuing user; a concurrent duplicate is reported as
``IdempotencyKeyTaken`` so the use case can answer with the stored command.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ogk.modules.commands.application.repositories import IdempotencyKeyTaken
from ogk.modules.commands.domain.command import Command
from ogk.modules.commands.domain.values import (
    CLOSED_BY_EXPIRY,
    CLOSED_BY_SUPERSESSION,
    DELIVERED,
    EXPIRED,
    LOCK_FAMILY,
    OPEN_STATUSES,
    PENDING,
    SUPERSEDED,
)
from ogk.modules.commands.infrastructure.models import RemoteCommandRow

_FIELDS = (
    "id",
    "parent_id",
    "device_id",
    "type",
    "grant_minutes",
    "seq",
    "status",
    "origin",
    "created_at",
    "expires_at",
    "delivered_at",
    "acknowledged_at",
    "completed_at",
    "failure_code",
    "closed_origin",
    "superseded_by_id",
    "issued_by_user_id",
    "child_request_id",
)


def to_command(row: RemoteCommandRow) -> Command:
    return Command(**{name: getattr(row, name) for name in _FIELDS})


class SqlCommandRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(
        self, command: Command, *, idempotency_key: str | None, request_hash: bytes | None
    ) -> None:
        row = RemoteCommandRow(
            **{name: getattr(command, name) for name in _FIELDS},
            idempotency_key=idempotency_key,
            request_hash=request_hash,
        )
        self._session.add(row)
        try:
            self._session.flush()
        except IntegrityError as exc:
            if idempotency_key is not None and "idempotency_key" in str(exc.orig):
                raise IdempotencyKeyTaken() from None
            raise

    def by_idempotency_key(
        self, user_id: uuid.UUID, key: str
    ) -> tuple[Command, bytes | None] | None:
        row = self._session.scalars(
            select(RemoteCommandRow).where(
                RemoteCommandRow.issued_by_user_id == user_id,
                RemoteCommandRow.idempotency_key == key,
            )
        ).first()
        return None if row is None else (to_command(row), row.request_hash)

    def get(self, parent_id: uuid.UUID, command_id: uuid.UUID) -> Command | None:
        row = self._session.scalars(
            select(RemoteCommandRow).where(
                RemoteCommandRow.id == command_id, RemoteCommandRow.parent_id == parent_id
            )
        ).first()
        return None if row is None else to_command(row)

    def for_device(self, device_id: uuid.UUID, command_id: uuid.UUID) -> Command | None:
        row = self._session.scalars(
            select(RemoteCommandRow).where(
                RemoteCommandRow.id == command_id, RemoteCommandRow.device_id == device_id
            )
        ).first()
        return None if row is None else to_command(row)

    def unacknowledged(self, device_id: uuid.UUID, now: dt.datetime, limit: int) -> list[Command]:
        rows = self._session.scalars(
            select(RemoteCommandRow)
            .where(
                RemoteCommandRow.device_id == device_id,
                RemoteCommandRow.status.in_((PENDING, DELIVERED)),
                RemoteCommandRow.expires_at > now,
            )
            .order_by(RemoteCommandRow.seq)
            .limit(limit)
        ).all()
        return [to_command(r) for r in rows]

    def delete_completed_before(self, cutoff: dt.datetime, limit: int) -> int:
        chunk = (
            select(RemoteCommandRow.id)
            .where(RemoteCommandRow.completed_at < cutoff)
            .order_by(RemoteCommandRow.completed_at)
            .limit(limit)
        )
        result = self._session.execute(
            delete(RemoteCommandRow).where(RemoteCommandRow.id.in_(chunk.scalar_subquery()))
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    def expire_due(self, now: dt.datetime, device_id: uuid.UUID | None = None) -> int:
        query = update(RemoteCommandRow).where(
            RemoteCommandRow.status.in_(sorted(OPEN_STATUSES)),
            RemoteCommandRow.expires_at <= now,
        )
        if device_id is not None:
            query = query.where(RemoteCommandRow.device_id == device_id)
        result = self._session.execute(
            query.values(
                status=EXPIRED,
                closed_origin=CLOSED_BY_EXPIRY,
                completed_at=RemoteCommandRow.expires_at,
            )
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    def save_transition(self, seen_status: str, command: Command) -> bool:
        result = self._session.execute(
            update(RemoteCommandRow)
            .where(RemoteCommandRow.id == command.id, RemoteCommandRow.status == seen_status)
            .values(
                status=command.status,
                delivered_at=command.delivered_at,
                acknowledged_at=command.acknowledged_at,
                completed_at=command.completed_at,
                failure_code=command.failure_code,
                closed_origin=command.closed_origin,
                superseded_by_id=command.superseded_by_id,
            )
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]

    def page(
        self,
        parent_id: uuid.UUID,
        device_id: uuid.UUID,
        *,
        after: tuple[dt.datetime, uuid.UUID] | None,
        limit: int,
    ) -> tuple[list[Command], bool]:
        query = select(RemoteCommandRow).where(
            RemoteCommandRow.parent_id == parent_id, RemoteCommandRow.device_id == device_id
        )
        if after is not None:
            created_at, last_id = after
            query = query.where(
                or_(
                    RemoteCommandRow.created_at < created_at,
                    and_(RemoteCommandRow.created_at == created_at, RemoteCommandRow.id < last_id),
                )
            )
        rows = self._session.scalars(
            query.order_by(RemoteCommandRow.created_at.desc(), RemoteCommandRow.id.desc()).limit(
                limit + 1
            )
        ).all()
        return [to_command(r) for r in rows[:limit]], len(rows) > limit

    def supersede_open_lock_family(
        self, device_id: uuid.UUID, by: uuid.UUID, now: dt.datetime
    ) -> list[uuid.UUID]:
        """Close every other open LOCK and UNLOCK of the device (research R-70)."""
        return list(
            self._session.scalars(
                update(RemoteCommandRow)
                .where(
                    RemoteCommandRow.device_id == device_id,
                    RemoteCommandRow.id != by,
                    RemoteCommandRow.type.in_(sorted(LOCK_FAMILY)),
                    RemoteCommandRow.status.in_(sorted(OPEN_STATUSES)),
                )
                .values(
                    status=SUPERSEDED,
                    closed_origin=CLOSED_BY_SUPERSESSION,
                    superseded_by_id=by,
                    completed_at=now,
                )
                .returning(RemoteCommandRow.id)
            )
        )
