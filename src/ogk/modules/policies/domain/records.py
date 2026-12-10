"""What the policies repositories store and return (data-model.md §3.4)."""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from dataclasses import dataclass

from ogk.modules.policies.domain.canonical import canonical_json
from ogk.modules.policies.domain.content import PolicyContent
from ogk.modules.policies.domain.effective import PolicySource


def content_hash(content: PolicyContent) -> bytes:
    """``policy_versions.content_hash``: SHA-256 of the canonical content JSON."""
    return hashlib.sha256(canonical_json(content.to_dict())).digest()


@dataclass(frozen=True, slots=True)
class StoredPolicy:
    """A child policy, or a device override (``scope = 'DEVICE'``)."""

    id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    scope: str
    device_id: uuid.UUID | None
    current_version: int
    retired_at: dt.datetime | None
    updated_at: dt.datetime


@dataclass(frozen=True, slots=True)
class StoredVersion:
    """One immutable version."""

    id: uuid.UUID
    policy_id: uuid.UUID
    version: int
    content: PolicyContent
    content_hash: bytes
    created_by: uuid.UUID | None
    created_at: dt.datetime


@dataclass(frozen=True, slots=True)
class DevicePolicyState:
    """A device's effective revision, its inputs and the cached signed document (R-18, R-42)."""

    device_id: uuid.UUID
    source: PolicySource
    effective_revision: int
    classification_revision: int
    exemption_revision: int
    compiled_revision: int | None
    compiled_document: bytes | None
    signature: bytes | None
    signing_key_id: str | None
    updated_at: dt.datetime
