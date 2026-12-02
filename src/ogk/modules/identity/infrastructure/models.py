"""ORM models for users and sessions (data-model.md §3.1).

Mapped now because migration 0001 creates these tables and the audit tables reference ``users``.
Repositories are added with the US1 identity work.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from ogk.platform.db.base import Base
from ogk.platform.db.types import UtcDateTime, UuidText


class UserRow(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('PARENT','ADMIN')", name="role"),
        CheckConstraint("status IN ('ACTIVE','DISABLED','PURGING')", name="status"),
        CheckConstraint("failed_login_count >= 0", name="failed_login_count"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    email_index: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    email_enc: Mapped[bytes] = mapped_column(LargeBinary())
    display_name_enc: Mapped[bytes] = mapped_column(LargeBinary())
    password_hash: Mapped[str] = mapped_column(String(255))
    must_change_password: Mapped[bool] = mapped_column(Boolean())
    temp_password_expires_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    status: Mapped[str] = mapped_column(String(16))
    failed_login_count: Mapped[int] = mapped_column(Integer())
    locked_until: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    password_changed_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="SET NULL")
    )
    version: Mapped[int] = mapped_column(Integer())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class SessionRow(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        Index("ix_sessions_user_id_revoked_at", "user_id", "revoked_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="CASCADE")
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    csrf_token_hash: Mapped[bytes] = mapped_column(LargeBinary(32))
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    revoked_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    password_change_only: Mapped[bool] = mapped_column(Boolean())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    # Last activity, for the 30-minute idle timeout (FR-005, R-08; migration 0002).
    last_used_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
