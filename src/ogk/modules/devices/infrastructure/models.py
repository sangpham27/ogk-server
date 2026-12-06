"""ORM models for device enrollment and identity (data-model.md §3.3; migration 0003).

Secrets are never stored: pairing codes, tokens, and fingerprints appear only as keyed hashes
(NFR-003, US2.22). Every household-owned row carries ``parent_id`` and reaches its child through
the composite key ``(child_id, parent_id)``, so a row can never point at another household's
child (R-28).
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ogk.platform.db.base import Base
from ogk.platform.db.types import LocalDateText, UtcDateTime, UuidText

DEVICE_STATUSES = ("ACTIVE", "DELETION_PENDING", "REVOKED", "REMOVED")
CREDENTIAL_KINDS = ("ACCESS", "REFRESH", "CHILD_VIEW")
REPORTED_STATES = ("ACTIVE", "LOCKED", "QUOTA_LOCKED", "SCHEDULE_LOCKED", "IDLE")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


def _child_of_household() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["child_id", "parent_id"], ["children.id", "children.parent_id"], ondelete="CASCADE"
    )


class DeviceRow(Base):
    """An enrolled Windows computer of one child. Never reactivated once revoked (FR-021)."""

    __tablename__ = "devices"
    __table_args__ = (
        _child_of_household(),
        CheckConstraint(_in("status", DEVICE_STATUSES), name="status"),
        CheckConstraint("length(name) BETWEEN 1 AND 64", name="name_length"),
        # One ACTIVE device per computer; a revoked or removed computer may enroll again (US2.20).
        Index(
            "uq_devices_fingerprint_hmac_active",
            "fingerprint_hmac",
            unique=True,
            sqlite_where=text("status = 'ACTIVE'"),
        ),
        Index("ix_devices_child_id_status", "child_id", "status"),
        Index("ix_devices_parent_id", "parent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    parent_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    child_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    fingerprint_hmac: Mapped[bytes] = mapped_column(LargeBinary(32))
    name: Mapped[str] = mapped_column(String(64))
    agent_version: Mapped[str] = mapped_column(String(64))
    os_version: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16))
    # Consent was given when the parent requested the pairing code; copied from it (FR-019).
    consent_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="CASCADE")
    )
    consent_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    consent_text_version: Mapped[str] = mapped_column(String(16))
    command_seq: Mapped[int] = mapped_column(Integer())
    enrolled_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    revoked_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    removed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    version: Mapped[int] = mapped_column(Integer())


class EnrollmentCodeRow(Base):
    """A single-use pairing code, stored only as a keyed hash (FR-016, FR-016a)."""

    __tablename__ = "enrollment_codes"
    __table_args__ = (
        _child_of_household(),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        Index(
            "ix_enrollment_codes_parent_id_consumed_at_expires_at",
            "parent_id",
            "consumed_at",
            "expires_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    code_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    parent_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    child_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    consent_text_version: Mapped[str] = mapped_column(String(16))
    consent_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    consumed_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    consumed_device_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="SET NULL")
    )
    # Set when the child is deleted (US8) or the parent account is disabled (US12).
    revoked_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())


class DeviceCredentialRow(Base):
    """An access, refresh, or child-view token, stored only as a hash (R-10)."""

    __tablename__ = "device_credentials"
    __table_args__ = (
        CheckConstraint(_in("kind", CREDENTIAL_KINDS), name="kind"),
        CheckConstraint("issued_with_id IS NULL OR kind = 'ACCESS'", name="issued_with_on_access"),
        Index("ix_device_credentials_device_id_kind_revoked_at", "device_id", "kind", "revoked_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    device_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True)
    family_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    expires_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
    used_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    rotation_key: Mapped[str | None] = mapped_column(String(36))
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("device_credentials.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    # An ACCESS row's REFRESH row of the same pair: the grace re-issue revokes exactly that pair.
    issued_with_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("device_credentials.id", ondelete="SET NULL")
    )


class DeviceStatusRow(Base):
    """Last reported state of a device (1:1). Online is derived, never stored (FR-046)."""

    __tablename__ = "device_status"
    __table_args__ = (
        CheckConstraint(_in("reported_state", REPORTED_STATES), name="reported_state"),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    last_heartbeat_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    reported_state: Mapped[str | None] = mapped_column(String(16))
    applied_effective_revision: Mapped[int | None] = mapped_column(Integer())
    reported_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())


class DeviceDailyUsageRow(Base):
    """Device-reported screen time per local day; only ever raised (R-25)."""

    __tablename__ = "device_daily_usage"
    __table_args__ = (
        CheckConstraint("used_sec BETWEEN 0 AND 86400", name="used_sec"),
        Index("ix_device_daily_usage_child_id_local_date", "child_id", "local_date"),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    local_date: Mapped[dt.date] = mapped_column(LocalDateText(), primary_key=True)
    child_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("children.id", ondelete="CASCADE")
    )
    used_sec: Mapped[int] = mapped_column(Integer())
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())
