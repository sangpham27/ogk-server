"""A child's policy history, read by the parent and by the child (tasks T174, T333; US7.1 - US7.4;
FR-075, FR-122, FR-123, SC-030; research R-81, R-82; Contract Pack v1.6.0).

``audit`` owns ``policy_audit_records`` (plan.md module 11), so the query lives here. One query
and one mapping serve both readers, so the parent's and the child's pages cannot drift: the
child's records (optionally of one device), newest first, with keyset pagination on ``seq``.

- ``source_ip`` is the decrypted address of the request that made the change, shown to the
  parent and the child alike (brief F4 + NT5); a ``SYSTEM`` record has none.
- The only difference between the readers: the child view returns ``actor_user_id`` null for an
  ``ADMIN`` actor (the contract's anonymization; no such record exists in v1).
- ``previous_value`` and ``new_value`` are the stored policy-content snapshots. An override
  removal's ``{"governed_by": ...}`` reference is not policy content, so it reads as ``null``:
  the device falls back to the child policy (contract ``PolicyAuditRecord``).

``audit`` is the lowest module layer, so it cannot import ``households`` or ``devices``: the
parent's ownership checks reach it as ports, bound in ``bootstrap``.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from ogk.modules.audit.domain.records import AuditStore, PolicyHistoryEntry
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.errors import NotFound
from ogk.shared.domain.value_objects import UtcInstant

StoreFactory = Callable[[UnitOfWork, FieldCipher], AuditStore]
Viewer = Literal["PARENT", "CHILD"]
# (uow, parent_id, child_id) -> the child is this household's (households.public, bootstrap)
ChildOwnership = Callable[[UnitOfWork, uuid.UUID, uuid.UUID], bool]
# (uow, parent_id, child_id, device_id) -> the device, in any status, is the child's (devices)
DeviceMembership = Callable[[UnitOfWork, uuid.UUID, uuid.UUID, uuid.UUID], bool]


@dataclass(frozen=True, slots=True)
class HistoryItem:
    id: uuid.UUID
    seq: int
    action: str
    policy_id: uuid.UUID
    device_id: uuid.UUID | None
    policy_version: int | None
    actor_user_id: uuid.UUID | None
    actor_role: str
    occurred_at: UtcInstant
    source_ip: str | None
    previous_value: dict[str, Any] | None
    new_value: dict[str, Any] | None


def _content(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    value = json.loads(text)
    if not isinstance(value, dict) or "governed_by" in value:
        return None
    return value


def to_item(entry: PolicyHistoryEntry, viewer: Viewer) -> HistoryItem:
    """The one mapping for both readers (SC-030)."""
    anonymized = viewer == "CHILD" and entry.actor_role == "ADMIN"
    return HistoryItem(
        id=entry.id,
        seq=entry.seq,
        action=entry.action,
        policy_id=entry.policy_id,
        device_id=entry.device_id,
        policy_version=entry.policy_version,
        actor_user_id=None if anonymized else entry.actor_user_id,
        actor_role=entry.actor_role,
        occurred_at=entry.occurred_at,
        source_ip=entry.source_ip,
        previous_value=_content(entry.previous_value),
        new_value=_content(entry.new_value),
    )


def _no_child(_uow: UnitOfWork, _parent: uuid.UUID, _child: uuid.UUID) -> bool:
    return False


def _no_device(_uow: UnitOfWork, _parent: uuid.UUID, _child: uuid.UUID, _dev: uuid.UUID) -> bool:
    return False


class PolicyHistory:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        cipher: FieldCipher,
        store_factory: StoreFactory,
        *,
        child_belongs: ChildOwnership = _no_child,
        device_belongs: DeviceMembership = _no_device,
    ) -> None:
        self._uow = uow
        self._cipher = cipher
        self._store_factory = store_factory
        self._child_belongs = child_belongs
        self._device_belongs = device_belongs

    def page(
        self,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        *,
        before_seq: int | None,
        limit: int,
        viewer: Viewer = "CHILD",
        device_id: uuid.UUID | None = None,
    ) -> tuple[list[HistoryItem], bool]:
        """Newest first; True when more entries follow the page. The child view's scope comes
        from its token alone, so no check is needed there."""

        def read(uow: UnitOfWork) -> tuple[list[HistoryItem], bool]:
            return self._read(
                uow,
                parent_id=parent_id,
                child_id=child_id,
                device_id=device_id,
                before_seq=before_seq,
                limit=limit,
                viewer=viewer,
            )

        return self._uow.run(read, write=False)

    def parent_page(
        self,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        *,
        device_id: uuid.UUID | None,
        before_seq: int | None,
        limit: int,
    ) -> tuple[list[HistoryItem], bool]:
        """The parent's read (FR-122): the child must be this household's, and ``device_id``
        one of the child's devices in any status, or one its records name after a purge;
        otherwise ``NotFound`` (404)."""

        def read(uow: UnitOfWork) -> tuple[list[HistoryItem], bool]:
            if not self._child_belongs(uow, parent_id, child_id):
                raise NotFound()
            if device_id is not None and not (
                self._device_belongs(uow, parent_id, child_id, device_id)
                or self._store_factory(uow, self._cipher).child_records_name_device(
                    parent_id, child_id, device_id
                )
            ):
                raise NotFound()
            return self._read(
                uow,
                parent_id=parent_id,
                child_id=child_id,
                device_id=device_id,
                before_seq=before_seq,
                limit=limit,
                viewer="PARENT",
            )

        return self._uow.run(read, write=False)

    def _read(
        self,
        uow: UnitOfWork,
        *,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        device_id: uuid.UUID | None,
        before_seq: int | None,
        limit: int,
        viewer: Viewer,
    ) -> tuple[list[HistoryItem], bool]:
        store = self._store_factory(uow, self._cipher)
        found = store.policy_history(
            parent_id, child_id, device_id=device_id, before_seq=before_seq, limit=limit + 1
        )
        return [to_item(e, viewer) for e in found[:limit]], len(found) > limit
