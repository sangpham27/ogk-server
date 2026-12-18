"""``privacy_deletions``: the server side of deletion requests (FR-079, FR-080, FR-128;
research R-89; tasks T412).

Every 60 s through the ``JobRunner`` lease, and kicked after each request: for each
``IN_PROGRESS`` request, oldest first, the child's events in the tombstone's range are deleted
(through ``ActivityDataEraser``; their sync records stay), then the usage rows of the range's
past child-local dates (through ``devices.public``), at most 1 000 rows per transaction with
the cancel token checked before each chunk; then the request is ``COMPLETED``. The deletion
day's usage stays while that day is still today in the child's time zone; once it has ended,
the day-end step deletes it and sets ``end_day_cleared_at`` (R-90, T191). For a ``CHILD``
request (R-92) all usage goes, today's included, then the remaining commands, the child policy,
every device override and the devices' derived policy state; after it completes the WAL is
checkpointed, so no earlier page holding the child's profile stays on disk (SC-035). A stopped
run leaves the request ``IN_PROGRESS``: the next run, or the start-up replay, finishes it.

A run that changed anything writes one structured log entry (actor ``SYSTEM``, origin
``job:privacy_deletions``, run time, counts), never an identifier, address or content.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from ogk.modules.privacy.application.context import PrivacyContext
from ogk.modules.privacy.domain.deletion import DeletionRequest, DeletionScope, Tombstone
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken
from ogk.shared.domain.value_objects import ParentScope

JOB_NAME = "privacy_deletions"
INTERVAL_SECONDS = 60
CHUNK = 1000
BATCH = 100  # requests read per pass
ORIGIN = f"job:{JOB_NAME}"
UTC = ZoneInfo("UTC")

log = logging.getLogger("ogk.privacy.deletions")


@dataclass(frozen=True)
class ServerDeletionRun:
    run_at: dt.datetime
    completed_requests: int
    deleted_events: int
    deleted_usage: int

    @property
    def changed(self) -> bool:
        return bool(self.completed_requests or self.deleted_events or self.deleted_usage)


class ExecuteServerDeletions:
    def __init__(self, ctx: PrivacyContext) -> None:
        self.ctx = ctx

    def run(self, token: CancelToken) -> ServerDeletionRun:
        ctx = self.ctx
        run_at = ctx.clock.now()
        completed = events = usage = 0
        seen: set[object] = set()
        while not token.cancelled:
            pending = [
                r
                for r in ctx.uow.run(lambda uow: ctx.deletions(uow).in_progress(BATCH), write=False)
                if r.id not in seen
            ]
            if not pending:
                break
            for request in pending:
                seen.add(request.id)  # _execute checks the token before every chunk
                done, deleted_events, deleted_usage = self._execute(request, token)
                completed += done
                events += deleted_events
                usage += deleted_usage
        if not token.cancelled:
            usage += self._day_ends(token)
        outcome = ServerDeletionRun(run_at, completed, events, usage)
        if outcome.changed:
            log.info(
                "privacy deletion run",
                extra={
                    "job": JOB_NAME,
                    "count": events + usage,
                    "details": {
                        "actor": "SYSTEM",
                        "origin": ORIGIN,
                        "run_at": run_at.isoformat(),
                        "completed_requests": completed,
                        "deleted_events": events,
                        "deleted_usage": usage,
                    },
                },
            )
        return outcome

    def _execute(self, request: DeletionRequest, token: CancelToken) -> tuple[int, int, int]:
        ctx = self.ctx
        found = ctx.uow.run(lambda uow: self._read(uow, request), write=False)
        if found is None:  # no tombstone: nothing this job can delete
            return 0, 0, 0
        tombstone, zone = found
        events = self._chunks(
            lambda uow: ctx.activity_eraser.delete_events(
                uow, request.child_id, tombstone.range_start, tombstone.range_end, CHUNK
            ),
            token,
        )
        start = tombstone.range_start
        first = None if start is None else start.astimezone(zone).date()
        if request.scope is DeletionScope.CHILD:
            last = dt.date.max  # a deleted child keeps no usage at all, today's included
        else:
            today = ctx.clock.now().astimezone(zone).date()
            last = min(tombstone.end_local_date, today - dt.timedelta(days=1))
        usage = 0
        if first is None or first <= last:
            usage = self._chunks(
                lambda uow: ctx.delete_usage(uow, request.child_id, first, last, CHUNK), token
            )
        if request.scope is DeletionScope.CHILD and not token.cancelled:
            self._child_data(request, token)
        if token.cancelled:
            return 0, events, usage
        now = ctx.clock.now()
        done = ctx.uow.run(lambda uow: ctx.deletions(uow).complete(request.id, now))
        if done and request.scope is DeletionScope.CHILD:
            ctx.checkpoint()  # no earlier page of the child's row stays in the WAL (SC-035)
        return int(done), events, usage

    def _child_data(self, request: DeletionRequest, token: CancelToken) -> None:
        """R-92: the child's requests (US10) and the remaining commands in chunks, then the child
        policy, every device override and the devices' derived policy state in one transaction."""
        ctx = self.ctx
        device_ids = [
            device_id
            for device_id, _ in ctx.uow.run(
                lambda uow: ctx.child_devices(uow, request.parent_id, request.child_id),
                write=False,
            )
        ]
        # The child's requests first, so no grant is left naming a request that is gone (US10).
        self._chunks(
            lambda uow: ctx.requests_eraser.delete_some(uow, request.child_id, CHUNK), token
        )
        self._chunks(lambda uow: ctx.commands_eraser.delete_some(uow, device_ids, CHUNK), token)
        if not token.cancelled:
            ctx.uow.run(lambda uow: ctx.delete_policies(uow, request.child_id, device_ids))

    def _read(self, uow: UnitOfWork, request: DeletionRequest) -> tuple[Tombstone, ZoneInfo] | None:
        tombstone = self.ctx.deletions(uow).tombstone_of(request.id)
        if tombstone is None:
            return None
        zone = self.ctx.children.time_zone_of(uow, ParentScope(request.parent_id), request.child_id)
        return tombstone, UTC if zone is None else zone.zone

    def _day_ends(self, token: CancelToken) -> int:
        """R-90: once a deletion day has ended in the child's time zone, its usage goes and the
        tombstone records it; from then on every report for that date is discarded."""
        ctx = self.ctx
        deleted = 0
        open_ends = ctx.uow.run(lambda uow: ctx.deletions(uow).open_day_ends(BATCH), write=False)
        for tombstone, parent_id in open_ends:
            if token.cancelled:
                break
            deleted += self._day_end(tombstone, parent_id, token)
        return deleted

    def _day_end(
        self, tombstone: Tombstone, parent_id: uuid.UUID | None, token: CancelToken
    ) -> int:
        ctx = self.ctx
        zone = ctx.uow.run(lambda uow: self._zone(uow, parent_id, tombstone), write=False)
        now = ctx.clock.now()
        if not tombstone.day_end_due(zone, now):
            return 0
        day = tombstone.end_local_date
        deleted = self._chunks(
            lambda uow: ctx.delete_usage(uow, tombstone.child_id, day, day, CHUNK), token
        )
        if not token.cancelled:
            ctx.uow.run(lambda uow: ctx.deletions(uow).clear_day_end(tombstone.id, now))
        return deleted

    def _zone(self, uow: UnitOfWork, parent_id: uuid.UUID | None, tombstone: Tombstone) -> ZoneInfo:
        if parent_id is None:
            return UTC
        zone = self.ctx.children.time_zone_of(uow, ParentScope(parent_id), tombstone.child_id)
        return UTC if zone is None else zone.zone

    def _chunks(self, delete: Callable[[UnitOfWork], int], token: CancelToken) -> int:
        total = 0
        while not token.cancelled:  # checked before each chunk
            deleted = self.ctx.uow.run(delete, write=True)
            total += deleted
            if deleted < CHUNK:
                break
        return total
