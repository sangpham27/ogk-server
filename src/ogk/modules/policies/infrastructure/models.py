"""ORM models for policies, their versions, exemptions and device policy state (0005).

data-model.md §3.4 and §3.5. A policy belongs to one household and reaches its child through the
composite key ``(child_id, parent_id)`` (R-28). Versions are immutable: a trigger blocks every
UPDATE, and every DELETE while the policy exists outside the account purge, so versions go only
with their policy (the child or device purge cascade). ``device_policy_state``
is created lazily by this module, so devices do not depend on policies (R-41).
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ogk.platform.db.base import Base
from ogk.platform.db.types import UtcDateTime, UuidText

SCOPES = ("CHILD", "DEVICE")
RULE_ACTIONS = ("ALLOW", "BLOCK")
MATCH_TYPES = ("EXE_NAME", "SHA256")
EXEMPTION_KINDS = ("EXE_NAME", "SHA256", "DOMAIN")
EXEMPTION_PURPOSES = ("EDUCATION", "EMERGENCY")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


class PolicyRow(Base):
    """A child policy, or a device override (``scope = 'DEVICE'``); one active of each."""

    __tablename__ = "policies"
    __table_args__ = (
        ForeignKeyConstraint(
            ["child_id", "parent_id"], ["children.id", "children.parent_id"], ondelete="CASCADE"
        ),
        CheckConstraint(_in("scope", SCOPES), name="scope"),
        CheckConstraint(
            "(scope = 'CHILD' AND device_id IS NULL)"
            " OR (scope = 'DEVICE' AND device_id IS NOT NULL)",
            name="scope_device",
        ),
        CheckConstraint("current_version >= 1", name="current_version"),
        Index(
            "uq_policies_child_id_active",
            "child_id",
            unique=True,
            sqlite_where=text("scope = 'CHILD' AND retired_at IS NULL"),
        ),
        Index(
            "uq_policies_device_id_active",
            "device_id",
            unique=True,
            sqlite_where=text("scope = 'DEVICE' AND retired_at IS NULL"),
        ),
        Index("ix_policies_parent_id", "parent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    parent_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    child_id: Mapped[uuid.UUID] = mapped_column(UuidText())
    scope: Mapped[str] = mapped_column(String(8))
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="CASCADE")
    )
    current_version: Mapped[int] = mapped_column(Integer())  # optimistic-concurrency anchor
    retired_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime())
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class PolicyVersionRow(Base):
    """One immutable version. Schedule index = day * 48 + slot, Monday = 0, local time."""

    __tablename__ = "policy_versions"
    __table_args__ = (
        CheckConstraint("weekday_quota_min BETWEEN 0 AND 1440", name="weekday_quota_min"),
        CheckConstraint("weekend_quota_min BETWEEN 0 AND 1440", name="weekend_quota_min"),
        CheckConstraint(
            "length(schedule_slots) = 336 AND schedule_slots NOT GLOB '*[^01]*'",
            name="schedule_slots",
        ),
        UniqueConstraint("policy_id", "version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    policy_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("policies.id", ondelete="CASCADE")
    )
    version: Mapped[int] = mapped_column(Integer())
    weekday_quota_min: Mapped[int] = mapped_column(Integer())
    weekend_quota_min: Mapped[int] = mapped_column(Integer())
    schedule_slots: Mapped[str] = mapped_column(String(336))
    safesearch_enabled: Mapped[bool] = mapped_column(Boolean())
    content_hash: Mapped[bytes] = mapped_column(LargeBinary(32))  # SHA-256 of canonical content
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())  # PolicyView.created_at


class PolicyAppRuleRow(Base):
    __tablename__ = "policy_app_rules"
    __table_args__ = (
        CheckConstraint(_in("action", RULE_ACTIONS), name="action"),
        CheckConstraint(_in("match_type", MATCH_TYPES), name="match_type"),
        CheckConstraint(
            "(match_type = 'EXE_NAME' AND length(value) BETWEEN 5 AND 128"
            " AND value = lower(value) AND value LIKE '%.exe')"
            " OR (match_type = 'SHA256' AND length(value) = 64"
            " AND value NOT GLOB '*[^0-9a-f]*')",
            name="value",
        ),
        CheckConstraint("length(reason) BETWEEN 1 AND 200", name="reason"),
        UniqueConstraint("policy_version_id", "match_type", "value"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    policy_version_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("policy_versions.id", ondelete="CASCADE")
    )
    action: Mapped[str] = mapped_column(String(8))
    match_type: Mapped[str] = mapped_column(String(8))
    value: Mapped[str] = mapped_column(String(128))
    reason: Mapped[str] = mapped_column(String(200))  # shown to the child


class PolicyDomainRuleRow(Base):
    __tablename__ = "policy_domain_rules"
    __table_args__ = (
        CheckConstraint(_in("action", RULE_ACTIONS), name="action"),
        CheckConstraint(
            "length(domain) BETWEEN 1 AND 253 AND domain = lower(domain)", name="domain"
        ),
        CheckConstraint("length(reason) BETWEEN 1 AND 200", name="reason"),
        UniqueConstraint("policy_version_id", "domain"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    policy_version_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("policy_versions.id", ondelete="CASCADE")
    )
    action: Mapped[str] = mapped_column(String(8))
    domain: Mapped[str] = mapped_column(String(253))  # lowercase IDNA A-label
    include_subdomains: Mapped[bool] = mapped_column(Boolean())
    reason: Mapped[str] = mapped_column(String(200))


class PolicyCategorySettingRow(Base):
    """A version always holds all six categories (validated)."""

    __tablename__ = "policy_category_settings"
    __table_args__ = (CheckConstraint(_in("action", RULE_ACTIONS), name="action"),)

    policy_version_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("policy_versions.id", ondelete="CASCADE"), primary_key=True
    )
    category_code: Mapped[str] = mapped_column(
        String(32), ForeignKey("domain_categories.code", ondelete="RESTRICT"), primary_key=True
    )
    action: Mapped[str] = mapped_column(String(8))


class DevicePolicyStateRow(Base):
    """The effective policy of one device. ``effective_revision`` only increases (R-18)."""

    __tablename__ = "device_policy_state"
    __table_args__ = (
        CheckConstraint("effective_revision >= 1", name="effective_revision"),
        Index("ix_device_policy_state_policy_id", "policy_id"),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(
        UuidText(), ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    # NO ACTION (checked at statement end): the governing policy cannot be deleted on its own,
    # but goes with its child in one statement.
    policy_id: Mapped[uuid.UUID] = mapped_column(UuidText(), ForeignKey("policies.id"))
    policy_version: Mapped[int] = mapped_column(Integer())
    effective_revision: Mapped[int] = mapped_column(Integer())
    classification_revision: Mapped[int] = mapped_column(Integer())  # input snapshot
    exemption_revision: Mapped[int] = mapped_column(Integer())  # input snapshot
    compiled_revision: Mapped[int | None] = mapped_column(Integer())
    compiled_document: Mapped[bytes | None] = mapped_column(LargeBinary())  # canonical JSON
    signature: Mapped[bytes | None] = mapped_column(LargeBinary(64))  # Ed25519
    signing_key_id: Mapped[str | None] = mapped_column(String(32))
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class ExemptedResourceRow(Base):
    """Always reachable (FR-038); seeded from the Contract Pack baseline by migration 0005."""

    __tablename__ = "exempted_resources"
    __table_args__ = (
        CheckConstraint(_in("kind", EXEMPTION_KINDS), name="kind"),
        CheckConstraint(_in("purpose", EXEMPTION_PURPOSES), name="purpose"),
        CheckConstraint(
            "include_subdomains = 0 OR kind = 'DOMAIN'", name="subdomains_only_for_domains"
        ),
        UniqueConstraint("kind", "value"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UuidText(), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    value: Mapped[str] = mapped_column(String(253))
    include_subdomains: Mapped[bool] = mapped_column(Boolean())
    purpose: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(128))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="SET NULL")
    )
