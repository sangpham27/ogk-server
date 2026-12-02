"""ORM model for child profiles (data-model.md §3.2; migration 0002)."""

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
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ogk.platform.db.base import Base
from ogk.platform.db.types import UtcDateTime, UuidText


class ChildRow(Base):
    __tablename__ = "children"
    __table_args__ = (
        CheckConstraint(
            "age_band IN ('UNDER_6','AGE_6_11','AGE_12_14','AGE_15_17')", name="age_band"
        ),
        UniqueConstraint("id", "parent_id"),
        UniqueConstraint("parent_id", "idempotency_key"),
        Index("ix_children_parent_id", "parent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    parent_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="CASCADE")
    )
    display_name_enc: Mapped[bytes] = mapped_column(LargeBinary())
    age_band: Mapped[str] = mapped_column(String(16))
    time_zone: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str | None] = mapped_column(String(36))
    request_hash: Mapped[bytes | None] = mapped_column(LargeBinary(32))
    version: Mapped[int] = mapped_column(Integer())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    # Soft delete (FR-079a, R-26): set when the parent deletes the child; the row is purged later.
    deleted_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
