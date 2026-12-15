"""ORM mapping of the privacy tables (data-model.md §3.10 and §3.6; migration 0009; R-88).

The constraints, foreign keys and indexes repeat migration 0009 exactly, so ``alembic check``
finds no drift between the models and the migrated schema. ``child_id`` has no foreign key on
purpose: requests and tombstones outlive a purged child (FR-079a, R-26).
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ogk.modules.privacy.domain.values import (
    CLOSED_INSTRUCTION_STATUSES,
    INSTRUCTION_STATUSES,
    SCOPES,
    SERVER_STATUSES,
)
from ogk.platform.db.base import Base
from ogk.platform.db.types import LocalDateText, UtcDateTime, UuidText


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


class DeletionRequestRow(Base):
    __tablename__ = "data_deletion_requests"
    __table_args__ = (
        CheckConstraint(f"scope IN ({_values(SCOPES)})", name="scope"),
        CheckConstraint(
            "scope <> 'CHILD' OR (range_start IS NULL AND range_end IS NULL)",
            name="child_has_no_range",
        ),
        CheckConstraint(
            "range_start IS NULL OR (range_end IS NOT NULL AND range_start < range_end)",
            name="range",
        ),
        CheckConstraint(f"server_status IN ({_values(SERVER_STATUSES)})", name="server_status"),
        CheckConstraint(
            "(server_status = 'COMPLETED') = (server_completed_at IS NOT NULL)",
            name="server_completed_at",
        ),
        UniqueConstraint("parent_id", "idempotency_key"),
        Index(
            "ix_data_deletion_requests_parent_id_child_id_created_at",
            "parent_id",
            "child_id",
            "created_at",
        ),
        Index(
            "ix_data_deletion_requests_in_progress",
            "created_at",
            sqlite_where=text("server_status = 'IN_PROGRESS'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    parent_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    child_id: Mapped[uuid.UUID] = mapped_column(UuidText())  # no FK (FR-079a)
    range_start: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    range_end: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="SET NULL")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(36))
    request_hash: Mapped[bytes | None] = mapped_column(LargeBinary(length=32))
    scope: Mapped[str] = mapped_column(Text())
    server_status: Mapped[str] = mapped_column(Text())
    server_completed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    journal_seq: Mapped[int | None] = mapped_column(Integer())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class DeletionInstructionRow(Base):
    __tablename__ = "device_deletion_instructions"
    __table_args__ = (
        CheckConstraint(f"status IN ({_values(INSTRUCTION_STATUSES)})", name="status"),
        CheckConstraint("(status = 'CONFIRMED') = (confirmed_at IS NOT NULL)", name="confirmed_at"),
        CheckConstraint(
            f"(status IN ({_values(CLOSED_INSTRUCTION_STATUSES)})) = (closed_at IS NOT NULL)",
            name="closed_at",
        ),
        UniqueConstraint("deletion_request_id", "device_id"),
        Index("ix_device_deletion_instructions_device_id_status", "device_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    deletion_request_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("data_deletion_requests.id", ondelete="CASCADE")
    )
    device_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(Text())
    delivered_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    confirmed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    closed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())


class TombstoneRow(Base):
    __tablename__ = "deletion_tombstones"
    __table_args__ = (
        UniqueConstraint("deletion_request_id"),
        Index("ix_deletion_tombstones_child_id_range_end", "child_id", "range_end"),
        Index(
            "ix_deletion_tombstones_end_day_open",
            "end_local_date",
            sqlite_where=text("end_day_cleared_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    deletion_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("data_deletion_requests.id", ondelete="SET NULL")
    )
    child_id: Mapped[uuid.UUID] = mapped_column(UuidText())  # no FK (R-26)
    range_start: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    range_end: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    end_local_date: Mapped[dt.date] = mapped_column(LocalDateText())
    end_day_cleared_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class DeletionJournalStateRow(Base):
    __tablename__ = "deletion_journal_state"
    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint("applied_seq >= 0", name="applied_seq"),
    )

    id: Mapped[int] = mapped_column(Integer(), primary_key=True, autoincrement=False)
    applied_seq: Mapped[int] = mapped_column(Integer())
