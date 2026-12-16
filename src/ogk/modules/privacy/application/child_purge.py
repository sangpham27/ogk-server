"""``purge_deleted_children``: the final purge of a deleted child's row (task T418; US8.13;
FR-079a; research R-92). Hourly, under its lease.

A deleted child's row is deleted once its ``CHILD`` request is ``COMPLETED`` (its server data is
gone; a request already gone with ``retention_privacy`` counts as completed, R-95) and no device
row of the child remains (revoked devices go with ``purge_removed_devices``, 90 days after
revocation, R-68), so a revoked device keeps answering 403 ``DEVICE_REVOKED`` until
then. The request and the tombstone have no foreign key to the child and stay (their own
retention). Nothing is audited: the deletion was audited as ``CHILD_DELETED``.

A run that changed anything writes one structured log entry (actor ``SYSTEM``, origin, run time,
counts; no identifier, no address, no content).
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from functools import partial

from ogk.modules.privacy.application.context import PrivacyContext
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken

JOB_NAME = "purge_deleted_children"
INTERVAL_SECONDS = 60 * 60
BATCH = 100

log = logging.getLogger("ogk.privacy.children")


class PurgeDeletedChildren:
    def __init__(self, ctx: PrivacyContext) -> None:
        self.ctx = ctx

    def run(self, token: CancelToken) -> int:
        ctx = self.ctx
        run_at = ctx.clock.now()
        purged = 0
        candidates = ctx.uow.run(lambda uow: ctx.children.deleted_children(uow, BATCH), write=False)
        for child_id, parent_id in candidates:
            if token.cancelled:
                break
            if ctx.uow.run(partial(self._purge, child_id=child_id, parent_id=parent_id)):
                purged += 1
        if purged:
            log_run(JOB_NAME, run_at, {"purged_children": purged})
        return purged

    def _purge(self, uow: UnitOfWork, *, child_id: uuid.UUID, parent_id: uuid.UUID) -> bool:
        """Checked again inside the write transaction."""
        ctx = self.ctx
        if not ctx.deletions(uow).child_deletion_finished(child_id):
            return False
        if ctx.child_devices(uow, parent_id, child_id):
            return False
        return ctx.children.purge_deleted(uow, child_id)


def log_run(job: str, run_at: dt.datetime, counts: dict[str, int]) -> None:
    details = {"actor": "SYSTEM", "origin": f"job:{job}", "run_at": run_at.isoformat(), **counts}
    log.info(
        "deleted-child run",
        extra={"job": job, "count": sum(counts.values()), "details": details},
    )
