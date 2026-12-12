"""``retention_activity``: activity older than 90 days is deleted (tasks T359; FR-078;
research R-62, R-67; PRIVACY.md).

Every hour, through the ``JobRunner`` lease, events with ``ts < now - 90 d`` and sync records
with ``event_ts < now - 90 d`` are deleted, at most 1 000 rows per transaction, so heartbeats and
uploads wait at most one short transaction. Sync records go first, so no accepted record is left
pointing at a deleted event for longer than a chunk.

A run is a SYSTEM change: it writes one structured log entry (actor ``SYSTEM``, origin
``job:retention_activity``, run time, deleted counts), never a source address or content, and no
audit record (activity is not audited state, R-67). Daily usage and tombstones join this job in
Story 8 (T190).
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from ogk.modules.activity.application.context import ActivityContext
from ogk.modules.activity.domain.events import RETENTION
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken

JOB_NAME = "retention_activity"
INTERVAL_SECONDS = 60 * 60
CHUNK = 1000
ORIGIN = f"job:{JOB_NAME}"

log = logging.getLogger("ogk.activity.retention")


@dataclass(frozen=True)
class RetentionRun:
    run_at: dt.datetime
    deleted_events: int
    deleted_sync_records: int


class RetainActivity:
    def __init__(self, ctx: ActivityContext) -> None:
        self.ctx = ctx

    def run(self, token: CancelToken) -> RetentionRun:
        run_at = self.ctx.clock.now()
        cutoff = run_at - RETENTION
        sync = self._delete_all("delete_sync_records_before", cutoff, token)
        events = self._delete_all("delete_events_before", cutoff, token)
        outcome = RetentionRun(run_at, events, sync)
        log.info(
            "retention run",
            extra={
                "job": JOB_NAME,
                "count": events + sync,
                "details": {
                    "actor": "SYSTEM",
                    "origin": ORIGIN,
                    "run_at": run_at.isoformat(),
                    "deleted_events": events,
                    "deleted_sync_records": sync,
                },
            },
        )
        return outcome

    def _delete_all(self, method: str, cutoff: dt.datetime, token: CancelToken) -> int:
        total = 0
        while not token.cancelled:  # checked between chunks
            deleted = self.ctx.uow.run(partial(self._chunk, method, cutoff), write=True)
            total += deleted
            if deleted < CHUNK:
                break
        return total

    def _chunk(self, method: str, cutoff: dt.datetime, uow: UnitOfWork) -> int:
        delete: Callable[[dt.datetime, int], int] = getattr(self.ctx.events(uow), method)
        return delete(cutoff, CHUNK)
