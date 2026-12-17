"""Activity's part of a privacy deletion (FR-079, FR-080; T412; research R-89).

``privacy`` owns the port (``ActivityDataEraser``); ``bootstrap`` binds this adapter. The
child's events in the range are deleted in chunks; their sync records stay, with
``activity_event_id`` set to NULL explicitly first, so a re-upload of a deleted event is still
``DUPLICATE`` and never stored again.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import delete, select, update

from ogk.modules.activity.infrastructure.models import ActivityEventRow, EventSyncRecordRow
from ogk.platform.db.uow import UnitOfWork


class ActivityPrivacyEraser:
    def delete_events(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        start: dt.datetime | None,
        end: dt.datetime,
        limit: int,
    ) -> int:
        chunk = select(ActivityEventRow.id).where(
            ActivityEventRow.child_id == child_id, ActivityEventRow.ts <= end
        )
        if start is not None:
            chunk = chunk.where(ActivityEventRow.ts >= start)
        ids = list(uow.session.scalars(chunk.order_by(ActivityEventRow.id).limit(limit)))
        if not ids:
            return 0
        uow.session.execute(
            update(EventSyncRecordRow)
            .where(EventSyncRecordRow.activity_event_id.in_(ids))
            .values(activity_event_id=None)
        )
        result = uow.session.execute(delete(ActivityEventRow).where(ActivityEventRow.id.in_(ids)))
        return int(result.rowcount)  # type: ignore[attr-defined]
