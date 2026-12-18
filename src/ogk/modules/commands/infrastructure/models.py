"""ORM mapping of ``remote_commands`` (data-model.md §3.7; migration 0008).

The constraints, foreign keys and indexes repeat migration 0008 exactly, so ``alembic check``
finds no drift between the model and the migrated schema.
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

from ogk.modules.commands.domain.values import (
    CLOSED_ORIGINS,
    COMMAND_ORIGINS,
    COMMAND_STATUSES,
    COMMAND_TYPES,
    FAILURE_CODES,
    OPEN_STATUSES,
)
from ogk.platform.db.base import Base
from ogk.platform.db.types import UtcDateTime, UuidText


def _values(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


OPEN_PREDICATE = f"status IN ({_values(OPEN_STATUSES)})"


class RemoteCommandRow(Base):
    __tablename__ = "remote_commands"
    __table_args__ = (
        CheckConstraint(f"type IN ({_values(COMMAND_TYPES)})", name="type"),
        CheckConstraint(
            "(type = 'GRANT_EXTRA_TIME' AND coalesce(grant_minutes, 0) = 15)"
            " OR (type <> 'GRANT_EXTRA_TIME' AND grant_minutes IS NULL)",
            name="grant_minutes",
        ),
        CheckConstraint(f"status IN ({_values(COMMAND_STATUSES)})", name="status"),
        CheckConstraint(f"origin IN ({_values(COMMAND_ORIGINS)})", name="origin"),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        CheckConstraint(f"(completed_at IS NULL) = ({OPEN_PREDICATE})", name="completed_at"),
        CheckConstraint(
            f"failure_code IS NULL OR failure_code IN ({_values(FAILURE_CODES)})",
            name="failure_code_value",
        ),
        CheckConstraint("(failure_code IS NOT NULL) = (status = 'FAILED')", name="failure_code"),
        CheckConstraint(
            f"closed_origin IS NULL OR closed_origin IN ({_values(CLOSED_ORIGINS)})",
            name="closed_origin_value",
        ),
        CheckConstraint(
            "(closed_origin IS NOT NULL) = (status IN ('EXPIRED', 'SUPERSEDED'))",
            name="closed_origin",
        ),
        CheckConstraint(
            "(closed_origin = 'SUPERSEDED') = (status = 'SUPERSEDED')", name="superseded_origin"
        ),
        # 0010 (ADD COLUMN; research R-98): a link only on a child request's grant, one grant per
        # request (a partial unique index: SQLite refuses UNIQUE in ADD COLUMN).
        CheckConstraint(
            "child_request_id IS NULL OR (origin = 'CHILD_REQUEST' AND type = 'GRANT_EXTRA_TIME')",
            name="child_request",
        ),
        UniqueConstraint("device_id", "seq"),
        UniqueConstraint("issued_by_user_id", "idempotency_key"),
        Index("ix_remote_commands_open", "device_id", "seq", sqlite_where=text(OPEN_PREDICATE)),
        Index("ix_remote_commands_open_expiry", "expires_at", sqlite_where=text(OPEN_PREDICATE)),
        Index("ix_remote_commands_completed_at", "completed_at"),
        Index("ix_remote_commands_device_id_created_at", "device_id", "created_at"),
        Index(
            "uq_remote_commands_child_request_id",
            "child_request_id",
            unique=True,
            sqlite_where=text("child_request_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    parent_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    device_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="CASCADE")
    )
    type: Mapped[str] = mapped_column(Text())
    grant_minutes: Mapped[int | None] = mapped_column(Integer())
    seq: Mapped[int] = mapped_column(Integer())
    status: Mapped[str] = mapped_column(Text())
    origin: Mapped[str] = mapped_column(Text())
    issued_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="SET NULL")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(36))
    request_hash: Mapped[bytes | None] = mapped_column(LargeBinary(length=32))
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    delivered_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    acknowledged_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    completed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    failure_code: Mapped[str | None] = mapped_column(Text())
    closed_origin: Mapped[str | None] = mapped_column(Text())
    superseded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("remote_commands.id", ondelete="SET NULL")
    )
    # ON DELETE SET NULL is in the database (0010's ADD COLUMN, research R-98). SQLite allows only
    # a column-level REFERENCES clause in ADD COLUMN, and SQLAlchemy cannot reflect the name or
    # the ON DELETE action of a column-level foreign key, so declaring them here would make
    # ``alembic check`` report a difference that does not exist. The database action is asserted
    # at head from ``PRAGMA foreign_key_list('remote_commands')`` by
    # ``test_child_request_constraints_exist_at_head`` in
    # tests/integration/platform/test_schema_at_head.py, and exercised (a deleted request clears
    # the link) by tests/integration/platform/test_migration_0010.py.
    child_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("child_requests.id")
    )
