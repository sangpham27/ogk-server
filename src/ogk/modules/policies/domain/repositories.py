"""Repository ports of the policies use cases (implemented in ``policies.infrastructure``)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Protocol

from ogk.modules.policies.domain.content import PolicyContent
from ogk.modules.policies.domain.effective import PolicySource
from ogk.modules.policies.domain.exemptions import ExemptionSet
from ogk.modules.policies.domain.records import DevicePolicyState, StoredPolicy, StoredVersion


class PolicyRepository(Protocol):
    def create(
        self,
        *,
        policy_id: uuid.UUID,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        scope: str,
        device_id: uuid.UUID | None,
        version_id: uuid.UUID,
        content: PolicyContent,
        created_by: uuid.UUID | None,
        now: dt.datetime,
    ) -> None: ...

    def get(self, policy_id: uuid.UUID) -> StoredPolicy | None: ...
    def active_child_policy(self, child_id: uuid.UUID) -> StoredPolicy | None: ...
    def active_override(self, device_id: uuid.UUID) -> StoredPolicy | None: ...
    def current_version(self, policy_id: uuid.UUID) -> int: ...

    def publish(
        self,
        *,
        policy_id: uuid.UUID,
        expected_version: int,
        version_id: uuid.UUID,
        content: PolicyContent,
        created_by: uuid.UUID | None,
        now: dt.datetime,
    ) -> int | None: ...

    def retire(self, policy_id: uuid.UUID, now: dt.datetime) -> bool: ...
    def version(self, policy_id: uuid.UUID, version: int) -> StoredVersion | None: ...

    def versions_page(
        self, policy_id: uuid.UUID, *, before: int | None, limit: int
    ) -> list[StoredVersion]:
        """Newest first, versions below ``before`` (all when ``None``), at most ``limit``."""
        ...


class DevicePolicyStateRepository(Protocol):
    def get(self, device_id: uuid.UUID) -> DevicePolicyState | None: ...

    def ensure(
        self,
        device_id: uuid.UUID,
        source: PolicySource,
        *,
        classification_revision: int,
        exemption_revision: int,
        now: dt.datetime,
    ) -> DevicePolicyState: ...

    def bump(
        self,
        device_ids: Sequence[uuid.UUID],
        source: PolicySource,
        *,
        classification_revision: int,
        exemption_revision: int,
        now: dt.datetime,
    ) -> None: ...

    def cache(
        self,
        device_id: uuid.UUID,
        revision: int,
        document: bytes,
        signature: bytes,
        signing_key_id: str,
        *,
        now: dt.datetime,
    ) -> bool:
        """Store the signed document compiled for ``revision``; False if the revision moved."""
        ...


class ExemptionRepository(Protocol):
    def current(self) -> ExemptionSet: ...
