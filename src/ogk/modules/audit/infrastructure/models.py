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
    # Device changes (FR-022a; migration 0003)
    "ENROLLMENT_CODE_ISSUED",
    "DEVICE_ENROLLED",
    "DEVICE_RENAMED",
    "DEVICE_REVOKED",
    "DEVICE_REMOVED",
    # Remote commands (FR-121; migration 0008)
    "COMMAND_ISSUED",
    # Activity-data deletion requests (FR-126; migration 0009)
    "ACTIVITY_DELETION_REQUESTED",
    # Decisions on child requests (FR-135; migration 0010)
    "CHILD_REQUEST_APPROVED",
    "CHILD_REQUEST_REJECTED",
)
HOUSEHOLD_AUDIT_TARGETS = ("PARENT_ACCOUNT", "CHILD", "DEVICE", "ENROLLMENT_CODE")
HOUSEHOLD_AUDIT_ACTORS = ("PARENT", "DEVICE", "SYSTEM")
# Each actor type names exactly its own actor; the system names none (FR-022a).
HOUSEHOLD_ACTOR_IDENTITY = (
    "(actor_type = 'PARENT' AND actor_user_id IS NOT NULL AND actor_device_id IS NULL)"
    " OR (actor_type = 'DEVICE' AND actor_device_id IS NOT NULL AND actor_user_id IS NULL)"
    " OR (actor_type = 'SYSTEM' AND actor_user_id IS NULL AND actor_device_id IS NULL)"
)


# From 0005 (constitution 1.1.0, R-39): the refresh-reuse revocation is a DEVICE entry that is
# never refused for lack of an address; version-3 entries name their origin.
REFRESH_REUSE = (
    "actor_type = 'DEVICE' AND action = 'DEVICE_REVOKED' AND coalesce(origin, '') = 'refresh-reuse'"
)
HOUSEHOLD_SOURCE_IP = (
    f"source_ip_enc IS NOT NULL OR actor_type = 'SYSTEM' OR (hash_version = 3 AND {REFRESH_REUSE})"
)
HOUSEHOLD_ORIGIN = (
    "(hash_version <> 3 AND origin IS NULL) OR (hash_version = 3 AND ("
    "(actor_type = 'SYSTEM' AND origin IS NOT NULL AND origin <> 'refresh-reuse'"
    " AND source_ip_enc IS NULL)"
    " OR (actor_type <> 'SYSTEM' AND origin IS NULL)"
    f" OR ({REFRESH_REUSE})))"
)
ORIGIN_RUN_AT = "(origin IS NULL) = (origin_run_at IS NULL)"


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


class PolicyAuditRow(Base):
    __tablename__ = "policy_audit_records"
    __table_args__ = (
        CheckConstraint(_in("action", POLICY_AUDIT_ACTIONS), name="action"),
        CheckConstraint("actor_role IN ('PARENT','ADMIN','SYSTEM')", name="actor_role"),
        # From 0005 (constitution 1.1.0, R-39): SYSTEM, and only SYSTEM, has no address and names
        # its origin (the migration or job and when it ran).
        CheckConstraint(
            "(actor_role = 'SYSTEM') = (source_ip_enc IS NULL)", name="actor_has_source_ip"
        ),
        CheckConstraint("(actor_role = 'SYSTEM') = (origin IS NOT NULL)", name="origin"),
        CheckConstraint(ORIGIN_RUN_AT, name="origin_run_at"),
        CheckConstraint("hash_version IN (1)", name="hash_version"),  # R-40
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
    origin: Mapped[str | None] = mapped_column(String(64))  # e.g. migration:0005_policies
    origin_run_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    previous_value: Mapped[str | None] = mapped_column(Text())
    new_value: Mapped[str | None] = mapped_column(Text())
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary(32))
    record_hash: Mapped[bytes] = mapped_column(LargeBinary(32))
    hash_version: Mapped[int] = mapped_column(Integer())  # every writer states it
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class HouseholdAuditRow(Base):
    """Account, child-profile, and device changes (FR-073a, FR-022a). Values never hold PII.

    Only a ``SYSTEM`` entry may lack a source address; from hash version 3 (migration 0005) also
    the refresh-reuse revocation, recorded as ``DEVICE`` with origin ``refresh-reuse`` when no
    address was resolvable. The new CHECKs apply to version-3 entries only (R-39).
    """

    __tablename__ = "household_audit_records"
    __table_args__ = (
        CheckConstraint(_in("action", HOUSEHOLD_AUDIT_ACTIONS), name="action"),
        CheckConstraint(_in("target_type", HOUSEHOLD_AUDIT_TARGETS), name="target_type"),
        CheckConstraint(_in("actor_type", HOUSEHOLD_AUDIT_ACTORS), name="actor_type"),
        CheckConstraint(HOUSEHOLD_ACTOR_IDENTITY, name="actor_identity"),
        CheckConstraint(HOUSEHOLD_SOURCE_IP, name="actor_has_source_ip"),
        # Hash formula (R-14, R-39): 1 = US1 rows (PARENT only, actor type not hashed); 2 = rows
        # from 0003 to 0005; 3 = rows from 0005, also hashing the origin.
        CheckConstraint("hash_version IN (1, 2, 3)", name="hash_version"),
        CheckConstraint(
            "hash_version IN (2, 3) OR actor_type = 'PARENT'", name="hash_version_1_is_parent"
        ),
        CheckConstraint(HOUSEHOLD_ORIGIN, name="origin"),
        CheckConstraint(ORIGIN_RUN_AT, name="origin_run_at"),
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
    # Default PARENT keeps writers from before 0003 valid (the identity CHECK guards the rest).
    actor_type: Mapped[str] = mapped_column(String(16))  # every writer states it (0004, T296)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UuidText())
    actor_device_id: Mapped[uuid.UUID | None] = mapped_column(UuidText())  # no FK: kept on purge
    occurred_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    source_ip_enc: Mapped[bytes | None] = mapped_column(LargeBinary())
    origin: Mapped[str | None] = mapped_column(String(64))  # version 3 only (R-39)
    origin_run_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    previous_value: Mapped[str | None] = mapped_column(Text())
    new_value: Mapped[str | None] = mapped_column(Text())
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary(32))
    record_hash: Mapped[bytes] = mapped_column(LargeBinary(32))
    # Default 1 keeps writers from before 0003 (US1 formula) valid; the recorder writes 2.
    hash_version: Mapped[int] = mapped_column(Integer())  # every writer states it (0004, T296)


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
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    source_ip_enc: Mapped[bytes | None] = mapped_column(LargeBinary())
    reason_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
