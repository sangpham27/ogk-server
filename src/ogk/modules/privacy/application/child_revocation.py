"""``revoke_deleted_child_devices``: the 30-day revocation of a deleted child's devices (task
T418; US8.10 - US8.13; FR-079a, FR-124; research R-92). Hourly, under its lease.

A device still ``DELETION_PENDING`` (an open ``CHILD`` instruction) whose ``CHILD`` request is
more than 30 days old becomes ``REVOKED`` through ``devices.RevokeDeletedChildDevice``: household
``DEVICE_REVOKED`` with actor ``SYSTEM`` and origin ``job:revoke_deleted_child_devices`` (no
address), security event reason ``CHILD_DELETED``, its open instructions ``UNCONFIRMABLE``, its
socket closed ``4403`` after commit. One transaction per device. A device that confirmed was
revoked then already (actor ``DEVICE``, R-91).

A run that changed anything writes one structured log entry (actor ``SYSTEM``, origin, run time,
counts; no identifier, no address, no content).
"""

from __future__ import annotations

import datetime as dt
import uuid
from functools import partial

from ogk.modules.privacy.application.child_purge import log_run
from ogk.modules.privacy.application.context import PrivacyContext
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken
from ogk.shared.domain.audit_context import AuditContext

JOB_NAME = "revoke_deleted_child_devices"
INTERVAL_SECONDS = 60 * 60
GRACE = dt.timedelta(days=30)
BATCH = 100
ORIGIN = f"job:{JOB_NAME}"


class RevokeDeletedChildDevices:
    def __init__(self, ctx: PrivacyContext) -> None:
        self.ctx = ctx

    def run(self, token: CancelToken) -> int:
        ctx = self.ctx
        run_at = ctx.clock.now()
        before = run_at - GRACE
        revoked = 0
        devices = ctx.uow.run(
            lambda uow: ctx.deletions(uow).stale_child_devices(before, BATCH), write=False
        )
        for device_id in devices:
            if token.cancelled:
                break
            if ctx.uow.run(partial(self._revoke, device_id=device_id, run_at=run_at)):
                revoked += 1
        if revoked:
            log_run(JOB_NAME, run_at, {"revoked_devices": revoked})
        return revoked

    def _revoke(self, uow: UnitOfWork, *, device_id: uuid.UUID, run_at: dt.datetime) -> bool:
        audit = AuditContext.system(ORIGIN, run_at)
        return self.ctx.revoke_device.in_transaction(uow, device_id, audit, source_ip=None)
