"""The child's own policy history (tasks T333; US3.23; FR-075, G-4).

``audit`` owns ``policy_audit_records`` (plan.md module 11), so the query lives here and other
modules reach it only through ``audit/public.py``. The child view sees its own child's records
only, newest first, with keyset pagination on ``seq``:

- ``source_ip`` is never read: it is ``null`` on every entry, the 0005 backfill's ``SYSTEM``
  entry included;
- an administrator is not named (``actor_user_id`` null);
- ``previous_value`` and ``new_value`` are the stored policy-content snapshots. An override
  removal's ``{"governed_by": ...}`` reference is not policy content, so the child view shows it
  as ``null`` (the removed override stays visible as ``previous_value``).

The parent-scoped query and route come with T174 (User Story 7).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ogk.modules.audit.domain.records import AuditStore, PolicyHistoryEntry
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.value_objects import UtcInstant

StoreFactory = Callable[[UnitOfWork, FieldCipher], AuditStore]


@dataclass(frozen=True, slots=True)
class ChildHistoryItem:
    id: uuid.UUID
    seq: int
    action: str
    policy_id: uuid.UUID
    device_id: uuid.UUID | None
    policy_version: int | None
    actor_user_id: uuid.UUID | None
    actor_role: str
    occurred_at: UtcInstant
    previous_value: dict[str, Any] | None
    new_value: dict[str, Any] | None


def _content(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    value = json.loads(text)
    if not isinstance(value, dict) or "governed_by" in value:
        return None
    return value


def _item(entry: PolicyHistoryEntry) -> ChildHistoryItem:
    return ChildHistoryItem(
        id=entry.id,
        seq=entry.seq,
        action=entry.action,
        policy_id=entry.policy_id,
        device_id=entry.device_id,
        policy_version=entry.policy_version,
        actor_user_id=None if entry.actor_role == "ADMIN" else entry.actor_user_id,
        actor_role=entry.actor_role,
        occurred_at=entry.occurred_at,
        previous_value=_content(entry.previous_value),
        new_value=_content(entry.new_value),
    )


class ChildPolicyHistory:
    def __init__(
        self, uow: UnitOfWorkFactory, cipher: FieldCipher, store_factory: StoreFactory
    ) -> None:
        self._uow = uow
        self._cipher = cipher
        self._store_factory = store_factory

    def page(
        self, parent_id: uuid.UUID, child_id: uuid.UUID, *, before_seq: int | None, limit: int
    ) -> tuple[list[ChildHistoryItem], bool]:
        """Newest first; True when more entries follow the page."""

        def read(uow: UnitOfWork) -> tuple[list[ChildHistoryItem], bool]:
            store = self._store_factory(uow, self._cipher)
            found = store.child_policy_history(
                parent_id, child_id, before_seq=before_seq, limit=limit + 1
            )
            return [_item(e) for e in found[:limit]], len(found) > limit

        return self._uow.run(read, write=False)
