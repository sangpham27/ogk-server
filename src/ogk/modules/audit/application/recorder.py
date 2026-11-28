"""Transactional audit recording (research R-06, R-14; FR-073, FR-076, FR-077).

Every ``record_*`` call writes inside the caller's unit of work, so a business change and its audit
record commit or roll back together. Values must never contain passwords, tokens, or prohibited
surveillance data; callers pass only policy content and identifiers.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, TypeVar

from ogk.modules.audit.domain.records import (
    GENESIS_HASH,
    AdminAuditRecord,
    AuditStore,
    PolicyAuditRecord,
    SecurityEvent,
    to_json_text,
    verify_chain,
)
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.ids import IdGenerator
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.value_objects import UtcInstant

StoreFactory = Callable[[UnitOfWork, FieldCipher], AuditStore]
R = TypeVar("R", PolicyAuditRecord, AdminAuditRecord)


class AuditRecorderService:
    def __init__(
        self, cipher: FieldCipher, clock: Clock, ids: IdGenerator, store_factory: StoreFactory
    ) -> None:
        self._cipher = cipher
        self._clock = clock
        self._ids = ids
        self._store_factory = store_factory

    def _store(self, uow: UnitOfWork) -> AuditStore:
        if not uow.is_write:
            raise RuntimeError("audit records can only be written inside a write unit of work")
        return self._store_factory(uow, self._cipher)

    def record_policy_change(
        self,
        uow: UnitOfWork,
        ctx: AuditContext,
        *,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        policy_id: uuid.UUID,
        device_id: uuid.UUID | None,
        action: str,
        policy_version: int | None,
        previous_value: Mapping[str, Any] | None,
        new_value: Mapping[str, Any] | None,
    ) -> uuid.UUID:
        store = self._store(uow)
        last = store.last_policy_record(parent_id)
        seq, prev_hash = (1, GENESIS_HASH) if last is None else (last[0] + 1, last[1])
        record = PolicyAuditRecord(
            id=self._ids.new_id(),
            parent_id=parent_id,
            seq=seq,
            child_id=child_id,
            policy_id=policy_id,
            device_id=device_id,
            action=action,
            policy_version=policy_version,
            actor_user_id=ctx.actor_user_id,
            actor_role=ctx.actor_role,
            occurred_at=UtcInstant(self._clock.now()),
            source_ip=ctx.source_ip,
            previous_value=to_json_text(previous_value),
            new_value=to_json_text(new_value),
            prev_hash=prev_hash,
        )
        record = _with_hash(record)
        store.add_policy_record(record)
        return record.id

    def record_admin_action(
        self,
        uow: UnitOfWork,
        ctx: AuditContext,
        *,
        action: str,
        target_type: str,
        target_id: str | None,
        previous_value: Mapping[str, Any] | None,
        new_value: Mapping[str, Any] | None,
    ) -> uuid.UUID:
        if ctx.actor_user_id is None:
            raise ValueError("administrative actions require an actor")
        store = self._store(uow)
        record = AdminAuditRecord(
            id=self._ids.new_id(),
            actor_user_id=ctx.actor_user_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            occurred_at=UtcInstant(self._clock.now()),
            source_ip=ctx.source_ip,
            previous_value=to_json_text(previous_value),
            new_value=to_json_text(new_value),
            prev_hash=store.last_admin_hash() or GENESIS_HASH,
        )
        record = _with_hash(record)
        store.add_admin_record(record)
        return record.id

    def record_security_event(
        self,
        uow: UnitOfWork,
        *,
        event_type: str,
        user_id: uuid.UUID | None,
        device_id: uuid.UUID | None,
        source_ip: str | None,
        reason_code: str | None,
    ) -> uuid.UUID:
        event = SecurityEvent(
            id=self._ids.new_id(),
            type=event_type,
            user_id=user_id,
            device_id=device_id,
            occurred_at=UtcInstant(self._clock.now()),
            source_ip=source_ip,
            reason_code=reason_code,
        )
        self._store(uow).add_security_event(event)
        return event.id

    def verify_policy_chain(self, uow: UnitOfWork, parent_id: uuid.UUID) -> bool:
        records = self._store_factory(uow, self._cipher).policy_records(parent_id)
        return verify_chain(records)


def _with_hash(record: R) -> R:
    return replace(record, record_hash=record.computed_hash())
