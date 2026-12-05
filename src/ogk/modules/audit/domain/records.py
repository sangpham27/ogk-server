"""Audit records and the tamper-evident hash chain (research R-14). Standard library only."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ogk.shared.domain.canonical_json import canonical_json
from ogk.shared.domain.value_objects import UtcInstant

GENESIS_HASH = bytes(32)

# FR-073a: personal fields, child-profile fields, and secrets are never stored with their values in
# an audit record, only with this marker, so no child data outlives a child deletion (R-14).
CHANGED = "[changed]"
# ``name`` is a device name (FR-022a); the others are account and child-profile fields (FR-073a).
PROTECTED_FIELDS = frozenset({"email", "display_name", "age_band", "time_zone", "password", "name"})


def chain_hash(prev_hash: bytes, fields: Mapping[str, Any]) -> bytes:
    """SHA-256(prev_hash || canonical_json(fields)) over plaintext values."""
    return hashlib.sha256(prev_hash + canonical_json(dict(fields))).digest()


def to_json_text(value: Mapping[str, Any] | None) -> str | None:
    return None if value is None else canonical_json(dict(value)).decode("utf-8")


def _s(value: uuid.UUID | None) -> str | None:
    return None if value is None else str(value)


@dataclass(frozen=True, slots=True)
class PolicyAuditRecord:
    id: uuid.UUID
    parent_id: uuid.UUID
    seq: int
    child_id: uuid.UUID
    policy_id: uuid.UUID
    device_id: uuid.UUID | None
    action: str
    policy_version: int | None
    actor_user_id: uuid.UUID | None
    actor_role: str
    occurred_at: UtcInstant
    source_ip: str | None
    previous_value: str | None
    new_value: str | None
    prev_hash: bytes
    record_hash: bytes = b""

    def hash_fields(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "parent_id": str(self.parent_id),
            "seq": self.seq,
            "child_id": str(self.child_id),
            "policy_id": str(self.policy_id),
            "device_id": _s(self.device_id),
            "action": self.action,
            "policy_version": self.policy_version,
            "actor_user_id": _s(self.actor_user_id),
            "actor_role": self.actor_role,
            "occurred_at": self.occurred_at.isoformat(),
            "source_ip": self.source_ip,
            "previous_value": self.previous_value,
            "new_value": self.new_value,
        }

    def computed_hash(self) -> bytes:
        return chain_hash(self.prev_hash, self.hash_fields())


@dataclass(frozen=True, slots=True)
class AdminAuditRecord:
    id: uuid.UUID
    actor_user_id: uuid.UUID
    action: str
    target_type: str
    target_id: str | None
    occurred_at: UtcInstant
    source_ip: str | None
    previous_value: str | None
    new_value: str | None
    prev_hash: bytes
    record_hash: bytes = b""

    def hash_fields(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "actor_user_id": str(self.actor_user_id),
            "action": self.action,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "occurred_at": self.occurred_at.isoformat(),
            "source_ip": self.source_ip,
            "previous_value": self.previous_value,
            "new_value": self.new_value,
        }

    def computed_hash(self) -> bytes:
        return chain_hash(self.prev_hash, self.hash_fields())


HOUSEHOLD_HASH_V1 = 1  # US1 formula; rows written before migration 0003 (PARENT only)
HOUSEHOLD_HASH_V2 = 2  # every new entry: the US1 formula plus the actor fields (R-14)


@dataclass(frozen=True, slots=True, kw_only=True)
class HouseholdAuditRecord:
    """An account, child-profile, or device change in one household (FR-073a, FR-022a).

    The actor is the parent (``actor_user_id``), a device (``actor_device_id``), or the system
    (neither). ``hash_version`` selects the hash formula (research R-14):

    - 1: the US1 formula. It covers ``actor_user_id`` but not ``actor_type`` or
      ``actor_device_id``, so it is valid for PARENT entries only (the database enforces it).
    - 2: the US1 formula plus ``actor_type``, ``actor_user_id`` and ``actor_device_id``. Every
      new entry uses it, so rewriting who acted breaks the chain, for parent entries too.
    """

    id: uuid.UUID
    parent_id: uuid.UUID
    seq: int
    action: str
    target_type: str
    target_id: uuid.UUID
    actor_type: str
    actor_user_id: uuid.UUID | None
    actor_device_id: uuid.UUID | None
    occurred_at: UtcInstant
    source_ip: str | None
    previous_value: str | None
    new_value: str | None
    prev_hash: bytes
    hash_version: int
    record_hash: bytes = b""

    def hash_fields(self) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "id": str(self.id),
            "parent_id": str(self.parent_id),
            "seq": self.seq,
            "action": self.action,
            "target_type": self.target_type,
            "target_id": str(self.target_id),
            "actor_user_id": None if self.actor_user_id is None else str(self.actor_user_id),
            "occurred_at": self.occurred_at.isoformat(),
            "source_ip": self.source_ip,
            "previous_value": self.previous_value,
            "new_value": self.new_value,
        }
        if self.hash_version == HOUSEHOLD_HASH_V1:
            if self.actor_type != "PARENT":
                raise ValueError("hash version 1 is valid for PARENT entries only")
            return fields
        if self.hash_version != HOUSEHOLD_HASH_V2:
            raise ValueError(f"unknown household audit hash version {self.hash_version}")
        fields["actor_type"] = self.actor_type
        fields["actor_device_id"] = (
            None if self.actor_device_id is None else str(self.actor_device_id)
        )
        return fields

    def computed_hash(self) -> bytes:
        return chain_hash(self.prev_hash, self.hash_fields())


@dataclass(frozen=True, slots=True)
class SecurityEvent:
    id: uuid.UUID
    type: str
    user_id: uuid.UUID | None
    device_id: uuid.UUID | None
    occurred_at: UtcInstant
    source_ip: str | None
    reason_code: str | None


def protected_values_only_marked(values: Mapping[str, Any] | None) -> None:
    """Refuse a real value for a protected field (FR-073a); only ``CHANGED`` may be stored."""
    for field in sorted(PROTECTED_FIELDS.intersection(values or {})):
        if values is not None and values[field] != CHANGED:
            raise ValueError(f'{field} may only be recorded as "{CHANGED}"')


def verify_chain(
    records: list[PolicyAuditRecord] | list[AdminAuditRecord] | list[HouseholdAuditRecord],
    anchor: bytes | None = GENESIS_HASH,
) -> bool:
    """True if every record hashes correctly and links to its predecessor.

    ``anchor`` is the expected ``prev_hash`` of the first record. ``None`` accepts any anchor,
    for chains whose oldest rows were removed by retention.
    """
    expected = anchor
    for record in records:
        if expected is not None and record.prev_hash != expected:
            return False
        try:
            computed = record.computed_hash()
        except ValueError:  # a hash version that does not fit the record: tampered
            return False
        if computed != record.record_hash:
            return False
        expected = record.record_hash
    return True


class AuditStore(Protocol):
    """Repository port for the three append-only stores (implemented in infrastructure)."""

    def last_policy_record(self, parent_id: uuid.UUID) -> tuple[int, bytes] | None: ...
    def add_policy_record(self, record: PolicyAuditRecord) -> None: ...
    def policy_records(self, parent_id: uuid.UUID) -> list[PolicyAuditRecord]: ...
    def last_household_record(self, parent_id: uuid.UUID) -> tuple[int, bytes] | None: ...
    def add_household_record(self, record: HouseholdAuditRecord) -> None: ...
    def household_records(self, parent_id: uuid.UUID) -> list[HouseholdAuditRecord]: ...

    def household_parent_ids(self) -> list[uuid.UUID]:
        """Every household that has at least one audit entry."""
        ...

    def last_admin_hash(self) -> bytes | None: ...
    def add_admin_record(self, record: AdminAuditRecord) -> None: ...
    def add_security_event(self, event: SecurityEvent) -> None: ...
