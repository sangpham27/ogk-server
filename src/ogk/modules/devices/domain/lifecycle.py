"""Device status and its only allowed changes (spec "Session 2026-12-05"; FR-021, US2.15 - US2.20).

``ACTIVE -> REVOKED -> REMOVED``, or ``ACTIVE -> REMOVED`` directly. ``DELETION_PENDING`` is set
by the child deletion (US8). Nothing leads back to ``ACTIVE``: enrolling the same computer again
creates a new device with its own consent record.
"""

from __future__ import annotations

from enum import StrEnum

from ogk.shared.domain.errors import Conflict, NotFound


class DeviceStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DELETION_PENDING = "DELETION_PENDING"
    REVOKED = "REVOKED"
    REMOVED = "REMOVED"

    @property
    def accepts_credentials(self) -> bool:
        return self is DeviceStatus.ACTIVE

    def revoke(self) -> DeviceStatus:
        """Only an ACTIVE device can be revoked; anything else is 409 and changes nothing."""
        if self is not DeviceStatus.ACTIVE:
            raise Conflict(message="Only an active device can be revoked.")
        return DeviceStatus.REVOKED

    def revoke_deleted(self) -> DeviceStatus:
        """A deleted child's device (``DELETION_PENDING``) ends ``REVOKED`` (US8, R-92): on its
        ``CHILD`` confirmation or after 30 days. Anything else is 409 and changes nothing."""
        if self is not DeviceStatus.DELETION_PENDING:
            raise Conflict(message="Only a deleted child's device can be revoked this way.")
        return DeviceStatus.REVOKED

    def remove(self) -> DeviceStatus:
        """ACTIVE and REVOKED devices can be removed; a removed device is gone (404)."""
        if self is DeviceStatus.REMOVED:
            raise NotFound()
        if self is DeviceStatus.DELETION_PENDING:
            raise Conflict(message="The device is being deleted with its child.")
        return DeviceStatus.REMOVED
