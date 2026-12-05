"""Repository ports for the devices module. Every method is scoped to a household (R-28)."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Protocol

from ogk.modules.devices.domain.credentials import DeviceCredential
from ogk.modules.devices.domain.device import Device
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.domain.pairing import EnrollmentCode


class EnrollmentCodeRepository(Protocol):
    def add(self, code: EnrollmentCode) -> None: ...

    def count_usable(self, parent_id: uuid.UUID, now: dt.datetime) -> int:
        """The parent's codes that are unused, unrevoked, and unexpired at ``now`` (FR-016a)."""
        ...

    def find_by_hash(self, code_hash: bytes) -> EnrollmentCode | None: ...

    def mark_consumed(self, code: EnrollmentCode) -> bool:
        """Store ``code``'s consumption only if the stored code is still usable (single use)."""
        ...


class DeviceRepository(Protocol):
    def has_active_fingerprint(self, fingerprint_hmac: bytes) -> bool: ...

    def add(self, device: Device) -> None:
        """Insert the device and its empty status row. ``DeviceAlreadyEnrolled`` on a race."""
        ...


@dataclass(frozen=True, slots=True)
class CredentialHolder:
    """A credential and the device it belongs to, found by the token hash alone."""

    credential: DeviceCredential
    device_status: DeviceStatus
    parent_id: uuid.UUID
    child_id: uuid.UUID


class CredentialRepository(Protocol):
    def add(self, credential: DeviceCredential) -> None: ...

    def find_by_hash(self, token_hash: bytes) -> CredentialHolder | None: ...
