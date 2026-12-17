"""``retention_privacy``: tombstones, deletion requests and journal lines follow their retention
(task T419; FR-078, FR-129; research R-93, R-95). Daily, under its lease (the R-84 pattern).

- **Tombstones** with ``range_end`` older than 90 days are deleted; never with their request
  (the request's foreign key is ``SET NULL``): late data older than 90 days is discarded anyway.
- **Requests** (their instructions cascade) are deleted 90 days after they are ``COMPLETED`` and
  their last instruction closed (``max(closed_at)``); never while an instruction is open.
- **Journal** lines older than 30 days are pruned (``pruned_through`` rises; a backup older than
  that is refused at start, R-93).

At most 1 000 rows per transaction, the token checked between chunks. A job of its own:
``retention_operational`` belongs to ``commands``, which may not touch ``privacy``'s tables
(R-33). Each run writes one structured log entry (actor ``SYSTEM``, origin, run time, counts; no
identifier, no address) and no audit record.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.privacy.application.context import PrivacyContext
from ogk.modules.privacy.application.repositories import DeletionRepository
from ogk.platform.jobs import CancelToken

JOB_NAME = "retention_privacy"
INTERVAL_SECONDS = 24 * 60 * 60
CHUNK = 1000
RETENTION = dt.timedelta(days=90)
JOURNAL_RETENTION = dt.timedelta(days=30)
ORIGIN = f"job:{JOB_NAME}"

log = logging.getLogger("ogk.privacy.retention")


@dataclass(frozen=True, slots=True)
class PrivacyRetentionRun:
    run_at: dt.datetime
    deleted_tombstones: int
    deleted_requests: int
    pruned_journal_entries: int


class RetainPrivacyRecords:
    def __init__(self, ctx: PrivacyContext) -> None:
        self.ctx = ctx

    def run(self, token: CancelToken) -> PrivacyRetentionRun:
        ctx = self.ctx
        run_at = ctx.clock.now()
        cutoff = run_at - RETENTION
        tombstones = self._delete_all(lambda d: d.delete_tombstones_before(cutoff, CHUNK), token)
        requests = self._delete_all(lambda d: d.delete_retired_requests(cutoff, CHUNK), token)
        pruned = 0 if token.cancelled else ctx.journal.prune(run_at - JOURNAL_RETENTION)
        outcome = PrivacyRetentionRun(run_at, tombstones, requests, pruned)
        log.info(
            "privacy retention run",
            extra={
                "job": JOB_NAME,
                "count": tombstones + requests + pruned,
                "details": {
                    "actor": "SYSTEM",
                    "origin": ORIGIN,
                    "run_at": run_at.isoformat(),
                    "deleted_tombstones": tombstones,
                    "deleted_requests": requests,
                    "pruned_journal_entries": pruned,
                },
            },
        )
        return outcome

    def _delete_all(self, chunk: Callable[[DeletionRepository], int], token: CancelToken) -> int:
        ctx = self.ctx
        total = 0
        while not token.cancelled:  # checked between chunks
            deleted = ctx.uow.run(lambda uow: chunk(ctx.deletions(uow)), write=True)
            total += deleted
            if deleted < CHUNK:
                break
        return total
