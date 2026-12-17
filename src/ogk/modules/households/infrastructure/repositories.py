"""Scoped SQL repository for child profiles (R-28; tasks T073).

Every query carries the household predicate of its ``OwnerScope``: ``parent_id`` for a parent, the
child's own id for a device or child-view identity. There is no unscoped lookup, and a deleted
child is never found.

``erase`` (US8, T267; research R-92) deletes a child in place: ``deleted_at`` and fixed
placeholders (an empty encrypted name, ``AGE_6_11``, ``UTC``) the same for every deleted child.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import Select, and_, delete, or_, select, update
from sqlalchemy.orm import Session as OrmSession

from ogk.modules.households.domain.child import AgeBand, Child
from ogk.modules.households.infrastructure.models import ChildRow
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.value_objects import (
    ChildViewScope,
    DeviceScope,
    OwnerScope,
    ParentScope,
    TimeZone,
)

DISPLAY_NAME_AAD = "children.display_name"
# The placeholders of a deleted child (R-92): the same for every one, so they reveal nothing.
ERASED_NAME = ""
ERASED_AGE_BAND = AgeBand.AGE_6_11
ERASED_TIME_ZONE = "UTC"


def scoped(query: Select[Any], scope: OwnerScope) -> Select[Any]:
    """Add the household predicate of ``scope`` to a query on ``children``. A deleted child
    (``deleted_at`` set, US8, R-92) is never found: every route about it is 404."""
    query = query.where(ChildRow.deleted_at.is_(None))
    if isinstance(scope, ParentScope):
        return query.where(ChildRow.parent_id == scope.parent_id)
    if isinstance(scope, ChildViewScope | DeviceScope):
        return query.where(ChildRow.id == scope.child_id)
    raise TypeError(f"unsupported scope {type(scope).__name__}")  # pragma: no cover


class SqlChildRepository:
    def __init__(self, session: OrmSession, cipher: FieldCipher) -> None:
        self._db = session
        self._cipher = cipher

    def _to_domain(self, row: ChildRow) -> Child:
        return Child(
            id=row.id,
            parent_id=row.parent_id,
            display_name=self._cipher.decrypt_str(row.display_name_enc, aad=DISPLAY_NAME_AAD),
            age_band=AgeBand(row.age_band),
            time_zone=TimeZone(row.time_zone),
            version=row.version,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def get(self, scope: OwnerScope, child_id: uuid.UUID) -> Child | None:
        row = self._db.scalar(scoped(select(ChildRow).where(ChildRow.id == child_id), scope))
        return None if row is None else self._to_domain(row)

    def page(
        self, scope: ParentScope, after: tuple[dt.datetime, uuid.UUID] | None, limit: int
    ) -> list[Child]:
        query = scoped(select(ChildRow), scope)
        if after is not None:
            created, last_id = after
            query = query.where(
                or_(
                    ChildRow.created_at > created,
                    and_(ChildRow.created_at == created, ChildRow.id > last_id),
                )
            )
        rows = self._db.scalars(query.order_by(ChildRow.created_at, ChildRow.id).limit(limit))
        return [self._to_domain(row) for row in rows]

    def by_idempotency_key(self, scope: ParentScope, key: str) -> tuple[Child, bytes] | None:
        row = self._db.scalar(
            scoped(select(ChildRow), scope).where(ChildRow.idempotency_key == key)
        )
        if row is None or row.request_hash is None:
            return None
        return self._to_domain(row), row.request_hash

    def add(self, child: Child, *, idempotency_key: str | None, request_hash: bytes | None) -> None:
        self._db.add(
            ChildRow(
                id=child.id,
                parent_id=child.parent_id,
                display_name_enc=self._cipher.encrypt(child.display_name, aad=DISPLAY_NAME_AAD),
                age_band=child.age_band.value,
                time_zone=child.time_zone.name,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                version=child.version,
                created_at=child.created_at,
                updated_at=child.updated_at,
            )
        )
        self._db.flush()

    def save(self, scope: ParentScope, child: Child, *, expected_version: int) -> bool:
        result = self._db.execute(
            update(ChildRow)
            .where(
                ChildRow.id == child.id,
                ChildRow.parent_id == scope.parent_id,
                ChildRow.version == expected_version,
            )
            .values(
                display_name_enc=self._cipher.encrypt(child.display_name, aad=DISPLAY_NAME_AAD),
                age_band=child.age_band.value,
                time_zone=child.time_zone.name,
                version=child.version,
                updated_at=child.updated_at,
            )
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]

    def erase(self, scope: ParentScope, child_id: uuid.UUID, now: dt.datetime) -> bool:
        """Mark the child deleted and erase its profile; False if it is not this household's
        or is deleted already."""
        result = self._db.execute(
            update(ChildRow)
            .where(
                ChildRow.id == child_id,
                ChildRow.parent_id == scope.parent_id,
                ChildRow.deleted_at.is_(None),
            )
            .values(
                display_name_enc=self._cipher.encrypt(ERASED_NAME, aad=DISPLAY_NAME_AAD),
                age_band=ERASED_AGE_BAND.value,
                time_zone=ERASED_TIME_ZONE,
                version=ChildRow.version + 1,
                updated_at=now,
                deleted_at=now,
            )
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]

    def deleted_children(self, limit: int) -> list[tuple[uuid.UUID, uuid.UUID]]:
        rows = self._db.execute(
            select(ChildRow.id, ChildRow.parent_id)
            .where(ChildRow.deleted_at.is_not(None))
            .order_by(ChildRow.deleted_at, ChildRow.id)
            .limit(limit)
        ).all()
        return [(child_id, parent_id) for child_id, parent_id in rows]

    def purge_deleted(self, child_id: uuid.UUID) -> bool:
        """Only a deleted child (``deleted_at`` set) is ever deleted here."""
        result = self._db.execute(
            delete(ChildRow).where(ChildRow.id == child_id, ChildRow.deleted_at.is_not(None))
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]
