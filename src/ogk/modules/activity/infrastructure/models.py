"""ORM mapping of the activity tables (data-model.md §3.6; migration 0007).

The constraints, foreign keys and indexes repeat migration 0007 exactly, so ``alembic check``
finds no drift between the models and the migrated schema.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, LargeBinary, Text
from sqlalchemy.orm import Mapped, mapped_column

from ogk.modules.activity.domain.events import EVENT_TYPES
from ogk.platform.db.base import Base
from ogk.platform.db.types import UtcDateTime, UuidText

_TYPES = ", ".join(f"'{t}'" for t in EVENT_TYPES)


class ActivityEventRow(Base):
    """The seven permitted fields only; ``subject`` as ciphertext plus its blind index."""

    __tablename__ = "activity_events"
    __table_args__ = (
        CheckConstraint(f"type IN ({_TYPES})", name="type"),
        CheckConstraint("duration_sec BETWEEN 0 AND 86400", name="duration_sec"),
        CheckConstraint("duration_sec = 0 OR type = 'app_stop'", name="duration_only_app_stop"),
        CheckConstraint("(subject_enc IS NULL) = (subject_index IS NULL)", name="subject_pair"),
        CheckConstraint(
            "subject_index IS NULL OR length(subject_index) = 32", name="subject_index_length"
        ),
        Index("ix_activity_events_child_id_ts", "child_id", "ts"),
        Index("ix_activity_events_device_id_ts", "device_id", "ts"),
        Index(
            "ix_activity_events_report", "child_id", "type", "ts", "subject_index", "duration_sec"
        ),
        Index("ix_activity_events_ts", "ts"),
    )

    id: Mapped[int] = mapped_column(Integer(), primary_key=True, autoincrement=True)
    ts: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    device_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="CASCADE")
    )
    child_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("children.id", ondelete="CASCADE")
    )
    type: Mapped[str] = mapped_column(Text())
    subject_enc: Mapped[bytes | None] = mapped_column(LargeBinary())
    subject_index: Mapped[bytes | None] = mapped_column(LargeBinary(length=32))
    duration_sec: Mapped[int] = mapped_column(Integer())
    policy_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("policies.id", ondelete="CASCADE")
    )


class EventSyncRecordRow(Base):
    """The contract's dedup key ``(device_id, event_id)``, kept apart from the event."""

    __tablename__ = "event_sync_records"
    __table_args__ = (
        CheckConstraint("outcome IN ('ACCEPTED', 'DISCARDED')", name="outcome"),
        Index("ix_event_sync_records_event_ts", "event_ts"),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    event_id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    outcome: Mapped[str] = mapped_column(Text())
    event_ts: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    activity_event_id: Mapped[int | None] = mapped_column(
        Integer(), ForeignKey("activity_events.id", ondelete="SET NULL")
    )
    received_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
