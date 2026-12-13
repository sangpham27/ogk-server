"""``purge_removed_devices`` (FR-021a; data-model.md §3.3 devices, purge rule; T288, T361;
research R-68, R-67).

A REVOKED or REMOVED device is due when ``coalesce(removed_at, revoked_at) + 90 d < now``. It is
deleted when it is due and nothing else still refers to it:

- no credential row (revoked ones stay on the revocation list until ``expires_at + 24 h``);
- every ``DeviceReferenceChecker`` reports no rows (commands, privacy, child requests; T236).

Then, in the same transaction and before the device row, the purge deletes the device's daily
usage and every bound ``DeviceDataEraser`` deletes its module's rows (activity events and sync
records, T361): these are covered by the 90-day promise, so they never hold a purge back (R-68).

The foreign-key cascade is never used to delete referencing data early: a device that still has
other references is skipped and retried on the next run. Household audit entries and security
events name the device by id only, without a foreign key, so they survive it. An ACTIVE device
is never purged.

Each run writes one structured log entry: actor ``SYSTEM``, origin ``job:purge_removed_devices``,
run time and deleted counts, no source address and no content (R-67).
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections import Counter
from collections.abc import Mapping
from functools import partial

from ogk.modules.devices.application.context import DevicesContext
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken

JOB_NAME = "purge_removed_devices"
INTERVAL_SECONDS = 60 * 60
RETENTION = dt.timedelta(days=90)
CHUNK = 100
ORIGIN = f"job:{JOB_NAME}"

log = logging.getLogger("ogk.devices.purge")

HANDLED_BY_PURGE: Mapping[str, str] = {
    "device_credentials": "the purge waits until none remain (deleted by cleanup_auth)",
    "device_daily_usage": "deleted explicitly by the purge, with the device (R-68)",
    "device_status": "deleted explicitly by the purge, with the device",
    "device_policy_state": "derived state of the device, deleted with it by the cascade",
    "enrollment_codes": "SET NULL; codes are deleted 24 h after use, long before the purge",
    "policies": (
        "the device's override, if any, goes with it by the cascade, with its versions;"
        " the policy audit records keep its history (data-model.md §3.4)"
    ),
    "security_events": "SET NULL is the allowed pseudonymization; the events are kept",
}
"""Every other table with a foreign key to ``devices`` needs a bound ``DeviceReferenceChecker`` or
``DeviceDataEraser`` (tests/integration/devices/test_purge_safety.py)."""


class PurgeRemovedDevices:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def run(self, token: CancelToken) -> int:
        ctx = self._ctx
        run_at = ctx.clock.now()
        before = run_at - RETENTION
        deleted: Counter[str] = Counter()
        after: uuid.UUID | None = None
        while True:
            chunk = ctx.uow.run(partial(self._candidates, before=before, after=after), write=False)
            for device_id in chunk:
                # Checked before each device (each is one transaction), so a stop waits for one
                # device's purge at most; the devices left wait for the next run.
                if token.cancelled:
                    break
                deleted.update(
                    ctx.uow.run(partial(self._purge, before=before, device_id=device_id))
                )
            if token.cancelled or len(chunk) < CHUNK:
                break
            after = chunk[-1]
        self._log(run_at, deleted)
        return deleted["devices"]

    def _candidates(
        self, uow: UnitOfWork, *, before: dt.datetime, after: uuid.UUID | None
    ) -> list[uuid.UUID]:
        return self._ctx.devices(uow).purge_candidates(before, after, CHUNK)

    def _purge(self, uow: UnitOfWork, *, before: dt.datetime, device_id: uuid.UUID) -> Counter[str]:
        """Check again inside the write transaction, then delete everything in it."""
        ctx = self._ctx
        devices = ctx.devices(uow)
        deleted: Counter[str] = Counter()
        if not devices.is_purge_candidate(device_id, before):
            return deleted
        if any(checker.has_references(uow, device_id) for checker in ctx.reference_checkers):
            return deleted
        deleted["device_daily_usage"] = ctx.usage(uow).delete_usage(device_id)
        for eraser in ctx.data_erasers:
            deleted.update(eraser.erase(uow, device_id))
        devices.delete(device_id)
        deleted["devices"] = 1
        return deleted

    @staticmethod
    def _log(run_at: dt.datetime, deleted: Counter[str]) -> None:
        details = {
            "actor": "SYSTEM",
            "origin": ORIGIN,
            "run_at": run_at.isoformat(),
            "deleted_devices": deleted["devices"],
            "deleted_usage_rows": deleted["device_daily_usage"],
            "deleted_events": deleted["activity_events"],
            "deleted_sync_records": deleted["event_sync_records"],
        }
        log.info(
            "purge run",
            extra={"job": JOB_NAME, "count": sum(deleted.values()), "details": details},
        )
