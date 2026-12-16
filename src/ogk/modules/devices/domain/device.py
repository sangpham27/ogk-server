"""The Device aggregate: one enrolled computer of one child (data-model.md §3.3; FR-019, FR-021).

Enrollment copies the parent's consent from the pairing code (who, when, which text version) and
records the enrollment time separately. The status only moves forward (see ``lifecycle``).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from dataclasses import dataclass

from ogk.modules.devices.domain.errors import VersionConflict
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.domain.pairing import EnrollmentCode
from ogk.shared.domain.errors import Conflict, InvalidValue

NAME_MAX = 64


def device_name(value: str) -> str:
    name = value.strip()
    if not 1 <= len(name) <= NAME_MAX:
        raise InvalidValue("device_name", "LENGTH_1_TO_64")
    return name


@dataclass(frozen=True, slots=True)
class Device:
    id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    fingerprint_hmac: bytes = dataclasses.field(repr=False)
    name: str
    agent_version: str
    os_version: str
    status: DeviceStatus
    consent_by_user_id: uuid.UUID
    consent_at: dt.datetime
    consent_text_version: str
    enrolled_at: dt.datetime
    command_seq: int = 0
    revoked_at: dt.datetime | None = None
    removed_at: dt.datetime | None = None
    version: int = 1

    @classmethod
    def enroll(
        cls,
        *,
        device_id: uuid.UUID,
        code: EnrollmentCode,
        fingerprint_hmac: bytes,
        name: str,
        agent_version: str,
        os_version: str,
        now: dt.datetime,
    ) -> Device:
        return cls(
            id=device_id,
            parent_id=code.parent_id,
            child_id=code.child_id,
            fingerprint_hmac=fingerprint_hmac,
            name=device_name(name),
            agent_version=agent_version,
            os_version=os_version,
            status=DeviceStatus.ACTIVE,
            consent_by_user_id=code.parent_id,
            consent_at=code.consent_at,
            consent_text_version=code.consent_text_version,
            enrolled_at=now,
        )

    def rename(self, name: str, *, expected_version: int) -> Device:
        """A new name (1 - 64 characters after trimming) for the version the parent saw."""
        new_name = device_name(name)
        if self.status is DeviceStatus.REMOVED:
            raise Conflict(message="A removed device cannot be renamed.")
        if expected_version != self.version:
            raise VersionConflict(self.version)
        return dataclasses.replace(self, name=new_name, version=self.version + 1)

    def revoke(self, now: dt.datetime) -> Device:
        return dataclasses.replace(
            self, status=self.status.revoke(), revoked_at=now, version=self.version + 1
        )

    def revoke_deleted(self, now: dt.datetime) -> Device:
        return dataclasses.replace(
            self, status=self.status.revoke_deleted(), revoked_at=now, version=self.version + 1
        )

    def remove(self, now: dt.datetime) -> Device:
        return dataclasses.replace(
            self, status=self.status.remove(), removed_at=now, version=self.version + 1
        )
