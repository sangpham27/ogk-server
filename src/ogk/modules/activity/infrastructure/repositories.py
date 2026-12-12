"""SQL adapter for ``EventStore`` (tasks T150; data-model.md §3.6; research R-58).

``subject`` is stored as ``subject_enc`` (AES-GCM with the field key, AAD
``activity_events.subject``) and ``subject_index`` (HMAC-SHA256 with the index key over
``activity.subject\0`` + subject, domain-separated from every other index), both NULL for an
empty subject. Accepted events are inserted in one statement that returns their ids in order,
then the sync records in another.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence

from sqlalchemy import delete, insert, select, tuple_
from sqlalchemy.orm import Session

from ogk.modules.activity.domain.events import Outcome, Verdict
from ogk.modules.activity.infrastructure.models import ActivityEventRow, EventSyncRecordRow
from ogk.platform.security.cipher import FieldCipher
from ogk.platform.security.hmac_index import BlindIndexer

SUBJECT_AAD = "activity_events.subject"
SUBJECT_INDEX_PREFIX = "activity.subject\0"
LOOKUP_CHUNK = 500


class SqlEventStore:
    def __init__(self, session: Session, cipher: FieldCipher, indexer: BlindIndexer) -> None:
        self._session = session
        self._cipher = cipher
        self._indexer = indexer

    def known(self, device_id: uuid.UUID, event_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        found: set[uuid.UUID] = set()
        for start in range(0, len(event_ids), LOOKUP_CHUNK):
            chunk = event_ids[start : start + LOOKUP_CHUNK]
            query = select(EventSyncRecordRow.event_id).where(
                EventSyncRecordRow.device_id == device_id,
                EventSyncRecordRow.event_id.in_(chunk),
            )
            found.update(self._session.execute(query).scalars())
        return found

    def add(
        self,
        device_id: uuid.UUID,
        items: Sequence[tuple[uuid.UUID, Verdict]],
        *,
        received_at: dt.datetime,
    ) -> None:
        accepted = [
            (event_id, v.event)
            for event_id, v in items
            if v.outcome is Outcome.ACCEPTED and v.event is not None
        ]
        ids: list[int] = []
        if accepted:
            rows = [
                {
                    "ts": event.ts,
                    "device_id": event.device_id,
                    "child_id": event.child_id,
                    "type": event.type,
                    "subject_enc": self._encrypt(event.subject),
                    "subject_index": self._index(event.subject),
                    "duration_sec": event.duration_sec,
                    "policy_id": event.policy_id,
                }
                for _, event in accepted
            ]
            statement = insert(ActivityEventRow).returning(
                ActivityEventRow.id, sort_by_parameter_order=True
            )
            ids = list(self._session.execute(statement, rows).scalars())
        records = [
            {
                "device_id": device_id,
                "event_id": event_id,
                "outcome": Outcome.ACCEPTED.value,
                "event_ts": event.ts,
                "activity_event_id": row_id,
                "received_at": received_at,
            }
            for (event_id, event), row_id in zip(accepted, ids, strict=True)
        ]
        records += [
            {
                "device_id": device_id,
                "event_id": event_id,
                "outcome": Outcome.DISCARDED.value,
                "event_ts": v.ts,
                "activity_event_id": None,
                "received_at": received_at,
            }
            for event_id, v in items
            if v.outcome is Outcome.DISCARDED and v.ts is not None
        ]
        if records:
            self._session.execute(insert(EventSyncRecordRow), records)

    def delete_events_before(self, cutoff: dt.datetime, limit: int) -> int:
        oldest = select(ActivityEventRow.id).where(ActivityEventRow.ts < cutoff).limit(limit)
        result = self._session.execute(
            delete(ActivityEventRow).where(ActivityEventRow.id.in_(oldest.scalar_subquery()))
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    def delete_sync_records_before(self, cutoff: dt.datetime, limit: int) -> int:
        key = tuple_(EventSyncRecordRow.device_id, EventSyncRecordRow.event_id)
        oldest = (
            select(EventSyncRecordRow.device_id, EventSyncRecordRow.event_id)
            .where(EventSyncRecordRow.event_ts < cutoff)
            .limit(limit)
        )
        result = self._session.execute(delete(EventSyncRecordRow).where(key.in_(oldest)))
        return int(result.rowcount)  # type: ignore[attr-defined]

    def _encrypt(self, subject: str) -> bytes | None:
        return self._cipher.encrypt(subject, aad=SUBJECT_AAD) if subject else None

    def _index(self, subject: str) -> bytes | None:
        return self._indexer.index(SUBJECT_INDEX_PREFIX + subject) if subject else None
