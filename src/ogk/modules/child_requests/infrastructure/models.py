"""ORM mapping of ``child_requests`` (data-model.md §3.8; migrations 0010 and 0011; research R-98).

The constraints, foreign keys and indexes repeat migration 0011 exactly, so ``alembic check``
finds no drift between the model and the migrated schema. There is no ``version`` column:
decisions use a conditional transition (analysis L4).
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ogk.modules.child_requests.domain.values import (
    EXECUTABLE_MAX_LENGTH,
    NOTE_MAX_LENGTH,
    PARENT_DECISIONS,
    REQUEST_STATUSES,
    REQUEST_TYPES,
)
from ogk.platform.db.base import Base
from ogk.platform.db.types import UtcDateTime, UuidText


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


PENDING = "status = 'PENDING'"


class ChildRequestRow(Base):
    __tablename__ = "child_requests"
    __table_args__ = (
        CheckConstraint(f"type IN ({_values(REQUEST_TYPES)})", name="type"),
        CheckConstraint("(type = 'BLOCKED_SITE') = (domain IS NOT NULL)", name="domain"),
        CheckConstraint(
            "(type = 'BLOCKED_APP') = (executable IS NOT NULL) AND (executable IS NULL"
            f" OR length(executable) BETWEEN 1 AND {EXECUTABLE_MAX_LENGTH})",
            name="executable",
        ),
        CheckConstraint(f"status IN ({_values(REQUEST_STATUSES)})", name="status"),
        CheckConstraint("(status = 'PENDING') = (decided_at IS NULL)", name="decided_at"),
        CheckConstraint(
            f"decided_by_user_id IS NULL OR status IN ({_values(PARENT_DECISIONS)})",
            name="decided_by_user_id",
        ),
        CheckConstraint(
            f"decision_note IS NULL OR (status IN ({_values(PARENT_DECISIONS)})"
            f" AND length(decision_note) BETWEEN 1 AND {NOTE_MAX_LENGTH})",
            name="decision_note",
        ),
        ForeignKeyConstraint(
            ["child_id", "parent_id"], ["children.id", "children.parent_id"], ondelete="CASCADE"
        ),
        Index(
            "uq_child_requests_device_id_idempotency_key",
            "device_id",
            "idempotency_key",
            unique=True,
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_child_requests_child_id_created_at", "child_id", "created_at"),
        Index("ix_child_requests_parent_id_status_created_at", "parent_id", "status", "created_at"),
        Index("ix_child_requests_pending_cap", "device_id", "type", sqlite_where=text(PENDING)),
        Index("ix_child_requests_pending", "created_at", sqlite_where=text(PENDING)),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    parent_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    child_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    device_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="CASCADE")
    )
    type: Mapped[str] = mapped_column(Text())
    domain: Mapped[str | None] = mapped_column(String(253))
    executable: Mapped[str | None] = mapped_column(String(EXECUTABLE_MAX_LENGTH))
    status: Mapped[str] = mapped_column(Text())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    decision_note: Mapped[str | None] = mapped_column(Text())
    idempotency_key: Mapped[str | None] = mapped_column(String(36))
    request_hash: Mapped[bytes | None] = mapped_column(LargeBinary(length=32))
