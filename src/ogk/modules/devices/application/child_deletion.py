"""Revoking a deleted child's device (US8, T267; FR-079a, FR-124; research R-91, R-92).

``RevokeDeletedChildDevice.in_transaction`` runs inside the caller's write unit of work: after
the device confirmed its ``CHILD`` instruction (``privacy``), and later for the 30-day job. A
``DELETION_PENDING`` device becomes ``REVOKED`` with every credential revoked; the deactivation
steps close its open work (privacy: its other open instructions ``UNCONFIRMABLE``); the household
record ``DEVICE_REVOKED`` is written with the caller's (``SYSTEM``) context and the security event
``DEVICE_REVOKED`` with reason ``CHILD_DELETED``. After commit the lifecycle listeners are told
and, unless the caller closes the socket itself (``close_socket=False``: the WebSocket answers
``deletion.confirm.ok`` first), the device's socket is closed with ``4403``.
"""

from __future__ import annotations

import uuid

from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext

CHILD_DELETED = "CHILD_DELETED"  # security_events.reason_code
DEVICE_REVOKED = "DEVICE_REVOKED"


class RevokeDeletedChildDevice:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def in_transaction(
        self,
        uow: UnitOfWork,
        device_id: uuid.UUID,
        audit: AuditContext,
        *,
        source_ip: str | None,
        close_socket: bool = True,
    ) -> bool:
        """False, and nothing changed, unless the device is ``DELETION_PENDING``."""
        ctx = self._ctx
        devices = ctx.devices(uow)
        device = devices.get(device_id)
        if device is None or device.status is not DeviceStatus.DELETION_PENDING:
            return False
        now = ctx.clock.now()
        devices.save(device.revoke_deleted(now))
        ctx.credentials(uow).revoke_all(device_id, now)
        ctx.deactivation.on_deactivation(uow, device_id, DEVICE_REVOKED)
        if close_socket:
            uow.on_commit(lambda: ctx.terminator.terminate(device_id))
        uow.on_commit(lambda: ctx.lifecycle.device_deactivated(device_id))
        ctx.audit.record_household_change(
            uow,
            audit,
            parent_id=device.parent_id,
            action=DEVICE_REVOKED,
            target_type="DEVICE",
            target_id=device_id,
            previous_value={"status": DeviceStatus.DELETION_PENDING.value},
            new_value={"status": DeviceStatus.REVOKED.value},
        )
        ctx.audit.record_security_event(
            uow,
            event_type=DEVICE_REVOKED,
            user_id=None,
            device_id=device_id,
            source_ip=source_ip,
            reason_code=CHILD_DELETED,
        )
        return True
