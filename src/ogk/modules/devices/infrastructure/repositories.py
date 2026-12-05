"""SQL adapters for the devices repository ports."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Select, delete, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ogk.modules.devices.domain.credentials import CredentialKind, DeviceCredential
from ogk.modules.devices.domain.device import Device
from ogk.modules.devices.domain.errors import DeviceAlreadyEnrolled
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.domain.pairing import EnrollmentCode
from ogk.modules.devices.domain.repositories import CredentialHolder, DeviceView
from ogk.modules.devices.infrastructure.models import (
    DeviceCredentialRow,
    DeviceDailyUsageRow,
    DeviceRow,
    DeviceStatusRow,
    EnrollmentCodeRow,
)


class SqlEnrollmentCodeRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, code: EnrollmentCode) -> None:
        self._session.add(
            EnrollmentCodeRow(
                id=code.id,
                code_hash=code.code_hash,
                parent_id=code.parent_id,
                child_id=code.child_id,
                consent_text_version=code.consent_text_version,
                consent_at=code.consent_at,
                created_at=code.created_at,
                expires_at=code.expires_at,
                consumed_at=code.consumed_at,
                consumed_device_id=code.consumed_device_id,
                revoked_at=code.revoked_at,
            )
        )
        self._session.flush()

    def count_usable(self, parent_id: uuid.UUID, now: dt.datetime) -> int:
        statement = select(func.count()).where(
            EnrollmentCodeRow.parent_id == parent_id,
            EnrollmentCodeRow.consumed_at.is_(None),
            EnrollmentCodeRow.revoked_at.is_(None),
            EnrollmentCodeRow.expires_at > now,
        )
        return int(self._session.execute(statement).scalar_one())

    def find_by_hash(self, code_hash: bytes) -> EnrollmentCode | None:
        row = self._session.execute(
            select(EnrollmentCodeRow).where(EnrollmentCodeRow.code_hash == code_hash)
        ).scalar_one_or_none()
        if row is None:
            return None
        return EnrollmentCode(
            id=row.id,
            parent_id=row.parent_id,
            child_id=row.child_id,
            code_hash=row.code_hash,
            consent_text_version=row.consent_text_version,
            consent_at=row.consent_at,
            created_at=row.created_at,
            expires_at=row.expires_at,
            consumed_at=row.consumed_at,
            consumed_device_id=row.consumed_device_id,
            revoked_at=row.revoked_at,
        )

    def delete_finished_before(self, cutoff: dt.datetime, limit: int) -> int:
        finished = or_(
            EnrollmentCodeRow.expires_at < cutoff, EnrollmentCodeRow.consumed_at < cutoff
        )
        chunk = list(
            self._session.scalars(select(EnrollmentCodeRow.id).where(finished).limit(limit))
        )
        if chunk:
            self._session.execute(delete(EnrollmentCodeRow).where(EnrollmentCodeRow.id.in_(chunk)))
        return len(chunk)

    def mark_consumed(self, code: EnrollmentCode) -> bool:
        if code.consumed_at is None:
            raise ValueError("mark_consumed needs a consumed code")
        result = self._session.execute(
            update(EnrollmentCodeRow)
            .where(
                EnrollmentCodeRow.id == code.id,
                EnrollmentCodeRow.consumed_at.is_(None),
                EnrollmentCodeRow.revoked_at.is_(None),
                EnrollmentCodeRow.expires_at > code.consumed_at,
            )
            .values(consumed_at=code.consumed_at, consumed_device_id=code.consumed_device_id)
        )
        return bool(result.rowcount == 1)  # type: ignore[attr-defined]


class SqlDeviceRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def has_active_fingerprint(self, fingerprint_hmac: bytes) -> bool:
        found = self._session.execute(
            select(DeviceRow.id).where(
                DeviceRow.fingerprint_hmac == fingerprint_hmac,
                DeviceRow.status == DeviceStatus.ACTIVE.value,
            )
        ).first()
        return found is not None

    def add(self, device: Device) -> None:
        self._session.add(
            DeviceRow(
                id=device.id,
                parent_id=device.parent_id,
                child_id=device.child_id,
                fingerprint_hmac=device.fingerprint_hmac,
                name=device.name,
                agent_version=device.agent_version,
                os_version=device.os_version,
                status=device.status.value,
                consent_by_user_id=device.consent_by_user_id,
                consent_at=device.consent_at,
                consent_text_version=device.consent_text_version,
                command_seq=device.command_seq,
                enrolled_at=device.enrolled_at,
                revoked_at=device.revoked_at,
                removed_at=device.removed_at,
                version=device.version,
            )
        )
        try:
            self._session.flush()
        except IntegrityError as exc:  # the partial unique index lost a race
            if "fingerprint_hmac" in str(exc.orig):
                raise DeviceAlreadyEnrolled() from None
            raise
        self._session.add(DeviceStatusRow(device_id=device.id))
        self._session.flush()

    def get(self, device_id: uuid.UUID) -> Device | None:
        row = self._session.get(DeviceRow, device_id)
        return None if row is None else _device(row)

    def find(self, parent_id: uuid.UUID, device_id: uuid.UUID) -> Device | None:
        row = self._session.execute(self._owned(parent_id).where(DeviceRow.id == device_id)).first()
        return None if row is None else _device(row[0])

    def view(self, parent_id: uuid.UUID, device_id: uuid.UUID) -> DeviceView | None:
        row = self._session.execute(
            self._owned_with_status(parent_id).where(DeviceRow.id == device_id)
        ).first()
        return None if row is None else _view(row[0], row[1])

    def views_of_child(
        self, parent_id: uuid.UUID, child_id: uuid.UUID, statuses: tuple[DeviceStatus, ...]
    ) -> list[DeviceView]:
        rows = self._session.execute(
            self._owned_with_status(parent_id)
            .where(
                DeviceRow.child_id == child_id,
                DeviceRow.status.in_([s.value for s in statuses]),
            )
            .order_by(DeviceRow.enrolled_at, DeviceRow.id)
        )
        return [_view(device, status) for device, status in rows]

    def purge_candidates(
        self, changed_before: dt.datetime, after: uuid.UUID | None, limit: int
    ) -> list[uuid.UUID]:
        query = self._purgeable(changed_before)
        if after is not None:
            query = query.where(DeviceRow.id > after)
        return list(self._session.scalars(query.order_by(DeviceRow.id).limit(limit)))

    def is_purge_candidate(self, device_id: uuid.UUID, changed_before: dt.datetime) -> bool:
        query = self._purgeable(changed_before).where(DeviceRow.id == device_id)
        return self._session.scalar(query) is not None

    @staticmethod
    def _purgeable(changed_before: dt.datetime) -> Select[uuid.UUID]:
        changed_at = func.coalesce(DeviceRow.removed_at, DeviceRow.revoked_at)
        return select(DeviceRow.id).where(
            DeviceRow.status.in_((DeviceStatus.REVOKED.value, DeviceStatus.REMOVED.value)),
            changed_at < changed_before,
            ~exists().where(DeviceCredentialRow.device_id == DeviceRow.id),
            ~exists().where(DeviceDailyUsageRow.device_id == DeviceRow.id),
        )

    def delete(self, device_id: uuid.UUID) -> None:
        self._session.execute(delete(DeviceStatusRow).where(DeviceStatusRow.device_id == device_id))
        self._session.execute(delete(DeviceRow).where(DeviceRow.id == device_id))

    def save(self, device: Device) -> None:
        result = self._session.execute(
            update(DeviceRow)
            .where(DeviceRow.id == device.id, DeviceRow.version == device.version - 1)
            .values(
                name=device.name,
                status=device.status.value,
                revoked_at=device.revoked_at,
                removed_at=device.removed_at,
                version=device.version,
            )
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            # Writers hold the database's write lock from their first read (BEGIN IMMEDIATE),
            # so this means a bug, not a race.
            raise RuntimeError(f"device {device.id} changed while it was being updated")

    @staticmethod
    def _owned(parent_id: uuid.UUID) -> Select[DeviceRow]:
        return select(DeviceRow).where(
            DeviceRow.parent_id == parent_id,
            DeviceRow.status != DeviceStatus.DELETION_PENDING.value,
        )

    @staticmethod
    def _owned_with_status(parent_id: uuid.UUID) -> Select[DeviceRow, DeviceStatusRow]:
        return (
            select(DeviceRow, DeviceStatusRow)
            .join(DeviceStatusRow, DeviceStatusRow.device_id == DeviceRow.id)
            .where(
                DeviceRow.parent_id == parent_id,
                DeviceRow.status != DeviceStatus.DELETION_PENDING.value,
            )
        )


class SqlCredentialRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, credential: DeviceCredential) -> None:
        self._session.add(
            DeviceCredentialRow(
                id=credential.id,
                device_id=credential.device_id,
                kind=credential.kind.value,
                token_hash=credential.token_hash,
                family_id=credential.family_id,
                expires_at=credential.expires_at,
                used_at=credential.used_at,
                rotation_key=credential.rotation_key,
                replaced_by_id=credential.replaced_by_id,
                revoked_at=credential.revoked_at,
                issued_with_id=credential.issued_with_id,
            )
        )
        self._session.flush()

    def find_by_hash(self, token_hash: bytes) -> CredentialHolder | None:
        found = self._session.execute(
            select(DeviceCredentialRow, DeviceRow)
            .join(DeviceRow, DeviceRow.id == DeviceCredentialRow.device_id)
            .where(DeviceCredentialRow.token_hash == token_hash)
        ).first()
        if found is None:
            return None
        row, device = found
        return CredentialHolder(
            credential=_credential(row),
            device_status=DeviceStatus(device.status),
            parent_id=device.parent_id,
            child_id=device.child_id,
            fingerprint_hmac=device.fingerprint_hmac,
        )

    def get(self, credential_id: uuid.UUID) -> DeviceCredential | None:
        row = self._session.get(DeviceCredentialRow, credential_id)
        return None if row is None else _credential(row)

    def save_rotation(self, credential: DeviceCredential) -> None:
        self._session.execute(
            update(DeviceCredentialRow)
            .where(DeviceCredentialRow.id == credential.id)
            .values(
                used_at=credential.used_at,
                rotation_key=credential.rotation_key,
                replaced_by_id=credential.replaced_by_id,
            )
        )

    def revoke_pair(self, refresh: DeviceCredential, now: dt.datetime) -> int:
        result = self._session.execute(
            update(DeviceCredentialRow)
            .where(
                DeviceCredentialRow.device_id == refresh.device_id,
                DeviceCredentialRow.revoked_at.is_(None),
                (DeviceCredentialRow.id == refresh.id)
                | (DeviceCredentialRow.issued_with_id == refresh.id),
            )
            .values(revoked_at=now)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    def delete_expired_before(self, cutoff: dt.datetime, limit: int) -> int:
        expired = DeviceCredentialRow.expires_at < cutoff
        chunk = list(
            self._session.scalars(select(DeviceCredentialRow.id).where(expired).limit(limit))
        )
        if chunk:
            self._session.execute(
                delete(DeviceCredentialRow).where(DeviceCredentialRow.id.in_(chunk))
            )
        return len(chunk)

    def revoke_all(self, device_id: uuid.UUID, now: dt.datetime) -> int:
        result = self._session.execute(
            update(DeviceCredentialRow)
            .where(
                DeviceCredentialRow.device_id == device_id,
                DeviceCredentialRow.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]


def _credential(row: DeviceCredentialRow) -> DeviceCredential:
    return DeviceCredential(
        id=row.id,
        device_id=row.device_id,
        kind=CredentialKind(row.kind),
        token_hash=row.token_hash,
        family_id=row.family_id,
        expires_at=row.expires_at,
        used_at=row.used_at,
        rotation_key=row.rotation_key,
        replaced_by_id=row.replaced_by_id,
        revoked_at=row.revoked_at,
        issued_with_id=row.issued_with_id,
    )


def _device(row: DeviceRow) -> Device:
    return Device(
        id=row.id,
        parent_id=row.parent_id,
        child_id=row.child_id,
        fingerprint_hmac=row.fingerprint_hmac,
        name=row.name,
        agent_version=row.agent_version,
        os_version=row.os_version,
        status=DeviceStatus(row.status),
        consent_by_user_id=row.consent_by_user_id,
        consent_at=row.consent_at,
        consent_text_version=row.consent_text_version,
        enrolled_at=row.enrolled_at,
        command_seq=row.command_seq,
        revoked_at=row.revoked_at,
        removed_at=row.removed_at,
        version=row.version,
    )


def _view(device: DeviceRow, status: DeviceStatusRow) -> DeviceView:
    return DeviceView(
        device=_device(device),
        last_heartbeat_at=status.last_heartbeat_at,
        reported_state=status.reported_state,
        applied_effective_revision=status.applied_effective_revision,
    )
