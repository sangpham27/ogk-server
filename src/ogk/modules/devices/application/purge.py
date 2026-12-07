"""``purge_removed_devices`` (FR-021a; data-model.md §3.3 devices, purge rule; T288).

A REVOKED or REMOVED device is deleted when ``coalesce(removed_at, revoked_at) + 90 d < now`` and
nothing else refers to it:

- no credential row (revoked ones stay on the revocation list until ``expires_at + 24 h``);
- no daily usage row (90-day retention);
- every ``DeviceReferenceChecker`` reports no rows (activity, commands, privacy, child requests;
  T236).

The foreign-key cascade is never used to delete referencing data early: a device that still has
any is skipped and retried on the next run. Household audit entries and security events name the
device by id only, without a foreign key, so they survive it. An ACTIVE device is never purged.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping
from functools import partial

from ogk.modules.devices.application.context import DevicesContext
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken

JOB_NAME = "purge_removed_devices"
INTERVAL_SECONDS = 60 * 60
RETENTION = dt.timedelta(days=90)
CHUNK = 100

HANDLED_BY_PURGE: Mapping[str, str] = {
    "device_credentials": "the purge waits until none remain (deleted by cleanup_auth)",
    "device_daily_usage": "the purge waits until none remain (90-day retention)",
    "device_status": "deleted explicitly by the purge, with the device",
    "device_policy_state": "derived state of the device, deleted with it by the cascade",
    "enrollment_codes": "SET NULL; codes are deleted 24 h after use, long before the purge",
    "policies": (
        "the device's override, if any, goes with it by the cascade, with its versions;"
        " the policy audit records keep its history (data-model.md §3.4)"
    ),
    "security_events": "SET NULL is the allowed pseudonymization; the events are kept",
}
"""Every other table with a foreign key to ``devices`` needs a bound ``DeviceReferenceChecker``
(tests/integration/devices/test_purge_safety.py)."""


class PurgeRemovedDevices:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def run(self, token: CancelToken) -> int:
        ctx = self._ctx
        before = ctx.clock.now() - RETENTION
        purged = 0
        after: uuid.UUID | None = None
        while not token.cancelled:  # checked between chunks of CHUNK devices
            chunk = ctx.uow.run(partial(self._candidates, before=before, after=after), write=False)
            for device_id in chunk:
                purged += ctx.uow.run(partial(self._purge, before=before, device_id=device_id))
            if len(chunk) < CHUNK:
                break
            after = chunk[-1]
        return purged

    def _candidates(
        self, uow: UnitOfWork, *, before: dt.datetime, after: uuid.UUID | None
    ) -> list[uuid.UUID]:
        return self._ctx.devices(uow).purge_candidates(before, after, CHUNK)

    def _purge(self, uow: UnitOfWork, *, before: dt.datetime, device_id: uuid.UUID) -> int:
        """Check again inside the write transaction, then delete."""
        devices = self._ctx.devices(uow)
        if not devices.is_purge_candidate(device_id, before):
            return 0
        if any(checker.has_references(uow, device_id) for checker in self._ctx.reference_checkers):
            return 0
        devices.delete(device_id)
        return 1
