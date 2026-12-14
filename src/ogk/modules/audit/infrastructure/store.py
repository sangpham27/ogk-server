"""SQLAlchemy implementation of the audit store; source IPs are encrypted at rest (R-12)."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ogk.modules.audit.domain.records import (
    AdminAuditRecord,
    HouseholdAuditRecord,
    PolicyAuditRecord,
    PolicyHistoryEntry,
    SecurityEvent,
)
from ogk.modules.audit.infrastructure.models import (
    AdminAuditRow,
    HouseholdAuditRow,
    PolicyAuditRow,
    SecurityEventRow,
)
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.value_objects import UtcInstant

POLICY_IP_AAD = "policy_audit_records.source_ip_enc"
ADMIN_IP_AAD = "admin_audit_records.source_ip_enc"
SECURITY_IP_AAD = "security_events.source_ip_enc"
HOUSEHOLD_IP_AAD = "household_audit_records.source_ip_enc"
# The window of the security_events_retention_only trigger (migration 0001, RETENTION_WINDOW):
# a row inside it cannot be deleted, so the retention job never asks for one (research R-84).
TRIGGER_FORMAT, TRIGGER_WINDOW = "%Y-%m-%dT%H:%M:%fZ", "-365 days"


class SqlAuditStore:
    def __init__(self, session: Session, cipher: FieldCipher) -> None:
        self._s = session
        self._cipher = cipher

    def _enc(self, value: str | None, aad: str) -> bytes | None:
        return None if value is None else self._cipher.encrypt(value, aad=aad)

    def _dec(self, value: bytes | None, aad: str) -> str | None:
        return None if value is None else self._cipher.decrypt_str(value, aad=aad)

    def last_policy_record(self, parent_id: uuid.UUID) -> tuple[int, bytes] | None:
        row = self._s.execute(
            select(PolicyAuditRow.seq, PolicyAuditRow.record_hash)
            .where(PolicyAuditRow.parent_id == parent_id)
            .order_by(PolicyAuditRow.seq.desc())
            .limit(1)
        ).first()
        return None if row is None else (row[0], row[1])

    def add_policy_record(self, record: PolicyAuditRecord) -> None:
        self._s.add(
            PolicyAuditRow(
                id=record.id,
                parent_id=record.parent_id,
                seq=record.seq,
                child_id=record.child_id,
                policy_id=record.policy_id,
                device_id=record.device_id,
                action=record.action,
                policy_version=record.policy_version,
                actor_user_id=record.actor_user_id,
                actor_role=record.actor_role,
                occurred_at=record.occurred_at.value,
                source_ip_enc=self._enc(record.source_ip, POLICY_IP_AAD),
                previous_value=record.previous_value,
                new_value=record.new_value,
                prev_hash=record.prev_hash,
                record_hash=record.record_hash,
                origin=record.origin,
                origin_run_at=_value(record.origin_run_at),
                hash_version=record.hash_version,
                created_at=_value(record.created_at or record.occurred_at),
            )
        )
        self._s.flush()

    def policy_records(self, parent_id: uuid.UUID) -> list[PolicyAuditRecord]:
        rows = self._s.execute(
            select(PolicyAuditRow)
            .where(PolicyAuditRow.parent_id == parent_id)
            .order_by(PolicyAuditRow.seq)
        ).scalars()
        return [
            PolicyAuditRecord(
                id=r.id,
                parent_id=r.parent_id,
                seq=r.seq,
                child_id=r.child_id,
                policy_id=r.policy_id,
                device_id=r.device_id,
                action=r.action,
                policy_version=r.policy_version,
                actor_user_id=r.actor_user_id,
                actor_role=r.actor_role,
                occurred_at=UtcInstant(r.occurred_at),
                source_ip=self._dec(r.source_ip_enc, POLICY_IP_AAD),
                previous_value=r.previous_value,
                new_value=r.new_value,
                prev_hash=r.prev_hash,
                record_hash=r.record_hash,
                origin=r.origin,
                origin_run_at=_instant(r.origin_run_at),
                hash_version=r.hash_version,
                created_at=UtcInstant(r.created_at),
            )
            for r in rows
        ]

    def policy_history(
        self,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        *,
        device_id: uuid.UUID | None,
        before_seq: int | None,
        limit: int,
    ) -> list[PolicyHistoryEntry]:
        """Newest first. One query for the parent and the child view (research R-81); the source
        address is decrypted for both (R-82, Contract Pack v1.6.0), None for ``SYSTEM``."""
        query = select(PolicyAuditRow).where(
            PolicyAuditRow.parent_id == parent_id, PolicyAuditRow.child_id == child_id
        )
        if device_id is not None:
            query = query.where(PolicyAuditRow.device_id == device_id)
        if before_seq is not None:
            query = query.where(PolicyAuditRow.seq < before_seq)
        rows = self._s.scalars(query.order_by(PolicyAuditRow.seq.desc()).limit(limit))
        return [
            PolicyHistoryEntry(
                id=r.id,
                seq=r.seq,
                policy_id=r.policy_id,
                device_id=r.device_id,
                action=r.action,
                policy_version=r.policy_version,
                actor_user_id=r.actor_user_id,
                actor_role=r.actor_role,
                occurred_at=UtcInstant(r.occurred_at),
                source_ip=self._dec(r.source_ip_enc, POLICY_IP_AAD),
                previous_value=r.previous_value,
                new_value=r.new_value,
            )
            for r in rows
        ]

    def child_records_name_device(
        self, parent_id: uuid.UUID, child_id: uuid.UUID, device_id: uuid.UUID
    ) -> bool:
        found = self._s.scalar(
            select(PolicyAuditRow.id)
            .where(
                PolicyAuditRow.parent_id == parent_id,
                PolicyAuditRow.child_id == child_id,
                PolicyAuditRow.device_id == device_id,
            )
            .limit(1)
        )
        return found is not None

    def last_admin_hash(self) -> bytes | None:
        # rowid preserves insertion order for this append-only table (ids are random UUIDs).
        result = (
            self._s.connection()
            .exec_driver_sql(
                "SELECT record_hash FROM admin_audit_records ORDER BY rowid DESC LIMIT 1"
            )
            .first()
        )
        return None if result is None else bytes(result[0])

    def last_household_record(self, parent_id: uuid.UUID) -> tuple[int, bytes] | None:
        row = self._s.execute(
            select(HouseholdAuditRow.seq, HouseholdAuditRow.record_hash)
            .where(HouseholdAuditRow.parent_id == parent_id)
            .order_by(HouseholdAuditRow.seq.desc())
            .limit(1)
        ).first()
        return None if row is None else (row.seq, row.record_hash)

    def add_household_record(self, record: HouseholdAuditRecord) -> None:
        self._s.add(
            HouseholdAuditRow(
                id=record.id,
                parent_id=record.parent_id,
                seq=record.seq,
                action=record.action,
                target_type=record.target_type,
                target_id=record.target_id,
                actor_type=record.actor_type,
                actor_user_id=record.actor_user_id,
                actor_device_id=record.actor_device_id,
                occurred_at=record.occurred_at.value,
                source_ip_enc=(
                    None
                    if record.source_ip is None
                    else self._cipher.encrypt(record.source_ip, aad=HOUSEHOLD_IP_AAD)
                ),
                previous_value=record.previous_value,
                new_value=record.new_value,
                prev_hash=record.prev_hash,
                record_hash=record.record_hash,
                hash_version=record.hash_version,
                origin=record.origin,
                origin_run_at=_value(record.origin_run_at),
            )
        )
        self._s.flush()

    def household_parent_ids(self) -> list[uuid.UUID]:
        query = select(HouseholdAuditRow.parent_id).distinct().order_by(HouseholdAuditRow.parent_id)
        return list(self._s.scalars(query))

    def policy_parent_ids(self) -> list[uuid.UUID]:
        query = select(PolicyAuditRow.parent_id).distinct().order_by(PolicyAuditRow.parent_id)
        return list(self._s.scalars(query))

    def household_records(self, parent_id: uuid.UUID) -> list[HouseholdAuditRecord]:
        rows = self._s.scalars(
            select(HouseholdAuditRow)
            .where(HouseholdAuditRow.parent_id == parent_id)
            .order_by(HouseholdAuditRow.seq)
        )
        return [self._household_record(r) for r in rows]

    def _household_record(self, r: HouseholdAuditRow) -> HouseholdAuditRecord:
        return HouseholdAuditRecord(
            id=r.id,
            parent_id=r.parent_id,
            seq=r.seq,
            action=r.action,
            target_type=r.target_type,
            target_id=r.target_id,
            actor_type=r.actor_type,
            actor_user_id=r.actor_user_id,
            actor_device_id=r.actor_device_id,
            occurred_at=UtcInstant(r.occurred_at),
            source_ip=(
                None
                if r.source_ip_enc is None
                else self._cipher.decrypt_str(r.source_ip_enc, aad=HOUSEHOLD_IP_AAD)
            ),
            previous_value=r.previous_value,
            new_value=r.new_value,
            prev_hash=r.prev_hash,
            hash_version=r.hash_version,
            record_hash=r.record_hash,
            origin=r.origin,
            origin_run_at=_instant(r.origin_run_at),
        )

    def add_admin_record(self, record: AdminAuditRecord) -> None:
        self._s.add(
            AdminAuditRow(
                id=record.id,
                actor_user_id=record.actor_user_id,
                action=record.action,
                target_type=record.target_type,
                target_id=record.target_id,
                occurred_at=record.occurred_at.value,
                source_ip_enc=self._enc(record.source_ip, ADMIN_IP_AAD),
                previous_value=record.previous_value,
                new_value=record.new_value,
                prev_hash=record.prev_hash,
                record_hash=record.record_hash,
                created_at=record.occurred_at.value,
            )
        )
        self._s.flush()

    def delete_security_events_before(self, cutoff: dt.datetime, limit: int) -> int:
        """At most ``limit`` events older than ``cutoff`` (the app clock's) and older than a year
        by SQLite's own clock, oldest first (T175; ``ix_security_events_occurred_at``)."""
        chunk = (
            select(SecurityEventRow.id)
            .where(
                SecurityEventRow.occurred_at < cutoff,
                SecurityEventRow.occurred_at < func.strftime(TRIGGER_FORMAT, "now", TRIGGER_WINDOW),
            )
            .order_by(SecurityEventRow.occurred_at)
            .limit(limit)
        )
        result = self._s.execute(
            delete(SecurityEventRow).where(SecurityEventRow.id.in_(chunk.scalar_subquery()))
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    def add_security_event(self, event: SecurityEvent) -> None:
        self._s.add(
            SecurityEventRow(
                id=event.id,
                type=event.type,
                user_id=event.user_id,
                device_id=event.device_id,
                occurred_at=event.occurred_at.value,
                source_ip_enc=self._enc(event.source_ip, SECURITY_IP_AAD),
                reason_code=event.reason_code,
                created_at=event.occurred_at.value,
            )
        )
        self._s.flush()


def _value(instant: UtcInstant | None) -> dt.datetime | None:
    return None if instant is None else instant.value


def _instant(value: dt.datetime | None) -> UtcInstant | None:
    return None if value is None else UtcInstant(value)
