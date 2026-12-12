"""ORM mapping of the activity tables (data-model.md §3.6; migration 0007).

The migration owns the schema (CHECKs, foreign keys, indexes); these classes map the columns the
repositories read and write.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Integer, LargeBinary, Text
from sqlalchemy.orm import Mapped, mapped_column

from ogk.platform.db.base import Base
from ogk.platform.db.types import UtcDateTime, UuidText


class ActivityEventRow(Base):
    """The seven permitted fields only; ``subject`` as ciphertext plus its blind index."""

    __tablename__ = "activity_events"

    id: Mapped[int] = mapped_column(Integer(), primary_key=True, autoincrement=True)
    ts: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    device_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    child_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    type: Mapped[str] = mapped_column(Text())
    subject_enc: Mapped[bytes | None] = mapped_column(LargeBinary())
    subject_index: Mapped[bytes | None] = mapped_column(LargeBinary())
    duration_sec: Mapped[int] = mapped_column(Integer())
    policy_id: Mapped[uuid.UUID] = mapped_column(UuidText())


class EventSyncRecordRow(Base):
    """The contract's dedup key ``(device_id, event_id)``, kept apart from the event."""

    __tablename__ = "event_sync_records"

    device_id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    outcome: Mapped[str] = mapped_column(Text())
    event_ts: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    activity_event_id: Mapped[int | None] = mapped_column(Integer())
    received_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
