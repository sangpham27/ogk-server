"""SQL adapters for the devices repository ports."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ogk.modules.devices.domain.credentials import CredentialKind, DeviceCredential
from ogk.modules.devices.domain.device import Device
from ogk.modules.devices.domain.errors import DeviceAlreadyEnrolled
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.domain.pairing import EnrollmentCode
from ogk.modules.devices.domain.repositories import CredentialHolder
from ogk.modules.devices.infrastructure.models import (
    DeviceCredentialRow,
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
        credential = DeviceCredential(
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
        )
        return CredentialHolder(
            credential=credential,
            device_status=DeviceStatus(device.status),
            parent_id=device.parent_id,
            child_id=device.child_id,
        )
