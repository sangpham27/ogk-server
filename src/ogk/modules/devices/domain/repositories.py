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

    def delete_finished_before(self, cutoff: dt.datetime, limit: int) -> int:
        """Delete up to ``limit`` codes that expired or were used before ``cutoff``."""
        ...

    def mark_consumed(self, code: EnrollmentCode) -> bool:
        """Store ``code``'s consumption only if the stored code is still usable (single use)."""
        ...


class DeviceRepository(Protocol):
    def has_active_fingerprint(self, fingerprint_hmac: bytes) -> bool: ...

    def add(self, device: Device) -> None:
        """Insert the device and its empty status row. ``DeviceAlreadyEnrolled`` on a race."""
        ...

    def get(self, device_id: uuid.UUID) -> Device | None: ...

    def find(self, parent_id: uuid.UUID, device_id: uuid.UUID) -> Device | None:
        """The parent's device, or None. Another household's device is None too (NFR-004).

        A DELETION_PENDING device belongs to a deleted child and is None as well.
        """
        ...

    def view(self, parent_id: uuid.UUID, device_id: uuid.UUID) -> DeviceView | None:
        """Like ``find``, with the device's last reported status."""
        ...

    def views_of_child(
        self, parent_id: uuid.UUID, child_id: uuid.UUID, statuses: tuple[DeviceStatus, ...]
    ) -> list[DeviceView]:
        """The child's devices with one of ``statuses``, oldest enrollment first."""
        ...

    def purge_candidates(
        self, changed_before: dt.datetime, after: uuid.UUID | None, limit: int
    ) -> list[uuid.UUID]:
        """REVOKED or REMOVED devices last changed before ``changed_before`` that hold no
        credential, by id after ``after``. Their daily usage is deleted with them (R-68)."""
        ...

    def is_purge_candidate(self, device_id: uuid.UUID, changed_before: dt.datetime) -> bool:
        """The same conditions as ``purge_candidates``, for one device."""
        ...

    def delete(self, device_id: uuid.UUID) -> None:
        """Delete the device and its status row (the purge, after every check)."""
        ...

    def save(self, device: Device) -> None:
        """Store name and status changes; the stored version must be ``device.version - 1``."""
        ...


class DeviceUsageRepository(Protocol):
    """``device_status`` and ``device_daily_usage`` (R-25, R-45): written by heartbeats only."""

    def report_status(
        self,
        device_id: uuid.UUID,
        *,
        reported_state: str,
        applied_effective_revision: int,
        at: dt.datetime,
    ) -> None:
        """Overwrite the device's last reported status."""
        ...

    def delete_usage(self, device_id: uuid.UUID) -> int:
        """Delete every daily usage row of the device (the purge, R-68); the number deleted."""
        ...

    def merge_usage(
        self,
        device_id: uuid.UUID,
        child_id: uuid.UUID,
        entries: list[tuple[dt.date, int]],
        now: dt.datetime,
    ) -> None:
        """Upsert each ``(local_date, used_sec)``, keeping the maximum per device and day."""
        ...

    def used_on(self, device_id: uuid.UUID, local_date: dt.date) -> int | None: ...


@dataclass(frozen=True, slots=True)
class DeviceView:
    """A device and its last reported status (``device_status``), for the parent's views."""

    device: Device
    last_heartbeat_at: dt.datetime | None
    reported_state: str | None
    applied_effective_revision: int | None


@dataclass(frozen=True, slots=True)
class CredentialHolder:
    """A credential and the device it belongs to, found by the token hash alone."""

    credential: DeviceCredential
    device_status: DeviceStatus
    parent_id: uuid.UUID
    child_id: uuid.UUID
    fingerprint_hmac: bytes


class CredentialRepository(Protocol):
    def add(self, credential: DeviceCredential) -> None: ...

    def find_by_hash(self, token_hash: bytes) -> CredentialHolder | None: ...

    def get(self, credential_id: uuid.UUID) -> DeviceCredential | None: ...

    def save_rotation(self, credential: DeviceCredential) -> None:
        """Store ``used_at``, ``rotation_key`` and ``replaced_by_id`` of a refresh token."""
        ...

    def revoke_pair(self, refresh: DeviceCredential, now: dt.datetime) -> int:
        """Revoke a refresh token and the access token issued with it (``issued_with_id``)."""
        ...

    def delete_expired_before(self, cutoff: dt.datetime, limit: int) -> int:
        """Delete up to ``limit`` credentials, revoked or not, that expired before ``cutoff``."""
        ...

    def revoke_all(self, device_id: uuid.UUID, now: dt.datetime) -> int:
        """Revoke every credential of the device that is not revoked yet."""
        ...
