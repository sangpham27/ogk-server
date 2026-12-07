"""Transactional audit recording (research R-06, R-14; FR-073, FR-076, FR-077).

Every ``record_*`` call writes inside the caller's unit of work, so a business change and its audit
record commit or roll back together. Values must never contain passwords, tokens, or prohibited
surveillance data; callers pass only policy content and identifiers.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any, TypeVar

from ogk.modules.audit.domain.records import (
    GENESIS_HASH,
    HOUSEHOLD_HASH_V3,
    POLICY_HASH_V1,
    AdminAuditRecord,
    AuditStore,
    HouseholdAuditRecord,
    PolicyAuditRecord,
    SecurityEvent,
    protected_values_only_marked,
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
R = TypeVar("R", PolicyAuditRecord, AdminAuditRecord, HouseholdAuditRecord)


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
        """Record a policy change in the household's policy chain (R-40).

        The actor is the requesting parent or administrator with the request's address, or
        ``SYSTEM`` with its origin (a migration or job). Devices never change policies.
        """
        if ctx.actor_role == "DEVICE":
            raise ValueError("policy changes are recorded for parents, administrators or SYSTEM")
        store = self._store(uow)
        last = store.last_policy_record(parent_id)
        seq, prev_hash = (1, GENESIS_HASH) if last is None else (last[0] + 1, last[1])
        now = UtcInstant(self._clock.now())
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
            occurred_at=now,
            source_ip=ctx.source_ip,
            previous_value=to_json_text(previous_value),
            new_value=to_json_text(new_value),
            prev_hash=prev_hash,
            origin=ctx.origin,
            origin_run_at=_instant(ctx.origin_run_at),
            hash_version=POLICY_HASH_V1,
            created_at=now,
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
        protected_values_only_marked(previous_value)
        protected_values_only_marked(new_value)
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

    def record_household_change(
        self,
        uow: UnitOfWork,
        ctx: AuditContext,
        *,
        parent_id: uuid.UUID,
        action: str,
        target_type: str,
        target_id: uuid.UUID,
        previous_value: Mapping[str, Any] | None,
        new_value: Mapping[str, Any] | None,
    ) -> uuid.UUID:
        """Record a change in one household (FR-073a, FR-022a; constitution 1.1.0, R-39).

        The actor is the parent of the request; a device of the household, for a change its own
        request triggered (enrollment, the refresh-reuse revocation); or ``SYSTEM`` with its
        origin, for a change no request triggered (a migration or job), with no address. The
        context guarantees each actor's address and origin rules. Protected fields may only carry
        the ``"[changed]"`` marker, and a ``CHILD_DELETED`` record holds identifiers only, so no
        child data survives the child in an audit record.
        """
        actor: tuple[str, uuid.UUID | None, uuid.UUID | None]
        if ctx.actor_role == "SYSTEM":
            actor = ("SYSTEM", None, None)
        elif ctx.actor_role == "DEVICE":
            actor = ("DEVICE", None, ctx.actor_device_id)
        else:
            actor = ("PARENT", ctx.actor_user_id, None)
        return self._household(
            uow,
            actor=actor,
            origin=(ctx.origin, _instant(ctx.origin_run_at)),
            source_ip=ctx.source_ip,
            parent_id=parent_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            previous_value=previous_value,
            new_value=new_value,
        )

    def record_household_device_change(
        self,
        uow: UnitOfWork,
        *,
        device_id: uuid.UUID,
        source_ip: str,
        parent_id: uuid.UUID,
        action: str,
        target_type: str,
        target_id: uuid.UUID,
        previous_value: Mapping[str, Any] | None,
        new_value: Mapping[str, Any] | None,
    ) -> uuid.UUID:
        """Record a change made by a device of the household (enrollment; FR-022a).

        The actor is the device; the source address is that of the device's request.
        """
        return self.record_household_change(
            uow,
            AuditContext.device(device_id, source_ip),
            parent_id=parent_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            previous_value=previous_value,
            new_value=new_value,
        )

    def _household(
        self,
        uow: UnitOfWork,
        *,
        actor: tuple[str, uuid.UUID | None, uuid.UUID | None],
        origin: tuple[str | None, UtcInstant | None],
        source_ip: str | None,
        parent_id: uuid.UUID,
        action: str,
        target_type: str,
        target_id: uuid.UUID,
        previous_value: Mapping[str, Any] | None,
        new_value: Mapping[str, Any] | None,
    ) -> uuid.UUID:
        actor_type, actor_user_id, actor_device_id = actor
        if action == "CHILD_DELETED" and (previous_value is not None or new_value is not None):
            raise ValueError("CHILD_DELETED records hold identifiers only")
        protected_values_only_marked(previous_value)
        protected_values_only_marked(new_value)
        store = self._store(uow)
        last = store.last_household_record(parent_id)
        seq, prev_hash = (1, GENESIS_HASH) if last is None else (last[0] + 1, last[1])
        record = HouseholdAuditRecord(
            id=self._ids.new_id(),
            parent_id=parent_id,
            seq=seq,
            action=action,
            target_type=target_type,
            target_id=target_id,
            actor_type=actor_type,
            actor_user_id=actor_user_id,
            actor_device_id=actor_device_id,
            occurred_at=UtcInstant(self._clock.now()),
            source_ip=source_ip,
            previous_value=to_json_text(previous_value),
            new_value=to_json_text(new_value),
            prev_hash=prev_hash,
            hash_version=HOUSEHOLD_HASH_V3,
            origin=origin[0],
            origin_run_at=origin[1],
        )
        record = _with_hash(record)
        store.add_household_record(record)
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

    def verify_household_chain(self, uow: UnitOfWork, parent_id: uuid.UUID) -> bool:
        records = self._store_factory(uow, self._cipher).household_records(parent_id)
        return verify_chain(records)

    def verify_household_chains(self, uow: UnitOfWork) -> ChainReport:
        """Every household's household chain (``ogk audit verify``, T297): counts only."""
        store = self._store_factory(uow, self._cipher)
        return _report(store.household_records(p) for p in store.household_parent_ids())

    def verify_policy_chains(self, uow: UnitOfWork) -> ChainReport:
        """Every household's policy chain (``ogk audit verify``, T307; R-40): counts only."""
        store = self._store_factory(uow, self._cipher)
        return _report(store.policy_records(p) for p in store.policy_parent_ids())


@dataclass(frozen=True, slots=True)
class ChainReport:
    """Counts only, so a report can be printed or logged without any household detail."""

    households: int
    records: int
    breaks: int


def _report(
    chains: Iterable[list[PolicyAuditRecord] | list[HouseholdAuditRecord]],
) -> ChainReport:
    households = records = breaks = 0
    for chain in chains:
        households += 1
        records += len(chain)
        breaks += 0 if verify_chain(chain) else 1
    return ChainReport(households=households, records=records, breaks=breaks)


def _instant(value: dt.datetime | None) -> UtcInstant | None:
    return None if value is None else UtcInstant(value)


def _with_hash(record: R) -> R:
    return replace(record, record_hash=record.computed_hash())
