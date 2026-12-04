"""ORM models for the append-only audit stores (data-model.md §3.9; research R-14)."""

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
)
from sqlalchemy.orm import Mapped, mapped_column

from ogk.platform.db.base import Base
from ogk.platform.db.types import UtcDateTime, UuidText

POLICY_AUDIT_ACTIONS = (
    "POLICY_CREATED",
    "POLICY_PUBLISHED",
    "OVERRIDE_CREATED",
    "OVERRIDE_REMOVED",
    "DATASET_CHANGED",
)
ADMIN_AUDIT_ACTIONS = (
    "PARENT_PROVISIONED",
    "PARENT_DISABLED",
    "PARENT_ENABLED",
    "PARENT_PURGED",
    "TEMP_PASSWORD_RESET",
    "CLASSIFICATION_CHANGED",
    "EXEMPTION_CHANGED",
)

HOUSEHOLD_AUDIT_ACTIONS = (
    "PASSWORD_CHANGED",
    "PROFILE_UPDATED",
    "CHILD_CREATED",
    "CHILD_UPDATED",
    "CHILD_DELETED",
)
HOUSEHOLD_AUDIT_TARGETS = ("PARENT_ACCOUNT", "CHILD")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


class PolicyAuditRow(Base):
    __tablename__ = "policy_audit_records"
    __table_args__ = (
        CheckConstraint(_in("action", POLICY_AUDIT_ACTIONS), name="action"),
        CheckConstraint("actor_role IN ('PARENT','ADMIN','SYSTEM')", name="actor_role"),
        CheckConstraint(
            "actor_role = 'SYSTEM' OR source_ip_enc IS NOT NULL", name="actor_has_source_ip"
        ),
        UniqueConstraint("parent_id", "seq"),
        Index("ix_policy_audit_records_child_id_occurred_at", "child_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    parent_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="CASCADE")
    )
    seq: Mapped[int] = mapped_column(Integer())
    child_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    policy_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    device_id: Mapped[uuid.UUID | None] = mapped_column(UuidText())
    action: Mapped[str] = mapped_column(String(32))
    policy_version: Mapped[int | None] = mapped_column(Integer())
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UuidText())
    actor_role: Mapped[str] = mapped_column(String(16))
    occurred_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    source_ip_enc: Mapped[bytes | None] = mapped_column(LargeBinary())
    previous_value: Mapped[str | None] = mapped_column(Text())
    new_value: Mapped[str | None] = mapped_column(Text())
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary(32))
    record_hash: Mapped[bytes] = mapped_column(LargeBinary(32))
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class HouseholdAuditRow(Base):
    """Account and child-profile changes made by the parent (FR-073a). Values never hold PII."""

    __tablename__ = "household_audit_records"
    __table_args__ = (
        CheckConstraint(_in("action", HOUSEHOLD_AUDIT_ACTIONS), name="action"),
        CheckConstraint(_in("target_type", HOUSEHOLD_AUDIT_TARGETS), name="target_type"),
        UniqueConstraint("parent_id", "seq"),
        Index("ix_household_audit_records_parent_id_occurred_at", "parent_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    parent_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="CASCADE")
    )
    seq: Mapped[int] = mapped_column(Integer())
    action: Mapped[str] = mapped_column(String(32))
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[uuid.UUID] = mapped_column(UuidText())  # no FK: survives child deletion
    actor_user_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    occurred_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    source_ip_enc: Mapped[bytes] = mapped_column(LargeBinary())
    previous_value: Mapped[str | None] = mapped_column(Text())
    new_value: Mapped[str | None] = mapped_column(Text())
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary(32))
    record_hash: Mapped[bytes] = mapped_column(LargeBinary(32))


class AdminAuditRow(Base):
    __tablename__ = "admin_audit_records"
    __table_args__ = (
        CheckConstraint(_in("action", ADMIN_AUDIT_ACTIONS), name="action"),
        Index("ix_admin_audit_records_occurred_at", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    action: Mapped[str] = mapped_column(String(32))
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(253))
    occurred_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    source_ip_enc: Mapped[bytes | None] = mapped_column(LargeBinary())
    previous_value: Mapped[str | None] = mapped_column(Text())
    new_value: Mapped[str | None] = mapped_column(Text())
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary(32))
    record_hash: Mapped[bytes] = mapped_column(LargeBinary(32))
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class SecurityEventRow(Base):
    __tablename__ = "security_events"
    __table_args__ = (Index("ix_security_events_occurred_at", "occurred_at"),)

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    type: Mapped[str] = mapped_column(String(40))
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="SET NULL")
    )
    # FK to devices(id) ON DELETE SET NULL is added by migration 0003 (tasks T088).
    device_id: Mapped[uuid.UUID | None] = mapped_column(UuidText())
    occurred_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    source_ip_enc: Mapped[bytes | None] = mapped_column(LargeBinary())
    reason_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
