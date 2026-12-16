"""``ReplayJournal``: the start-up journal replay (task T194; US8.9; FR-129, SC-033; research
R-93). Run by the lifespan after the schema check and before jobs, the gateway or any request.

1. Read the journal (a malformed line refuses the start: ``MalformedJournal``).
2. **Coverage**: ``H`` = ``deletion_journal_state.applied_seq``, ``P`` = ``pruned_through``;
   ``H < P`` refuses the start (``JournalCoverageRefused``): the database is older than the
   journal covers.
3. For every entry whose request the database lacks, one transaction re-creates the request
   (``journal_seq`` = the entry's), its tombstone and its instructions (the child's ACTIVE
   devices ``PENDING``, the others ``UNCONFIRMABLE``); a ``CHILD`` entry also erases the child
   again, moves its ACTIVE devices to ``DELETION_PENDING``, revokes its unused codes and deletes
   their open commands. Each deletion actually re-applied gets one household record
   (``ACTIVITY_DELETION_REQUESTED`` or ``CHILD_DELETED``, actor ``SYSTEM``, origin
   ``startup:replay``, identifiers and range only, no address); a deletion the database already
   holds adds nothing, so a normal restart writes no record (analysis M3).
4. Every ``IN_PROGRESS`` server deletion is completed and the due day-end steps run.
5. Every request without ``journal_seq`` is journaled (the crash gap between commit and append).
6. ``H`` is raised to the journal's last sequence.

One ``SYSTEM`` log entry with counts when anything changed. Not request-triggered: like a
migration, it runs before the application serves (constitution XII).
"""

from __future__ import annotations

import dataclasses
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from ogk.modules.privacy.application.context import PrivacyContext
from ogk.modules.privacy.application.request import ACTIVE, DELETION_PENDING, journal, stamp
from ogk.modules.privacy.domain.deletion import (
    DeletionRequest,
    DeletionScope,
    Tombstone,
    new_instruction,
)
from ogk.modules.privacy.domain.journal import JournalEntry
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.value_objects import ParentScope

# A start-up step, never request-triggered: the marker the SYSTEM-actor scan accepts besides a
# scheduled job's JOB_NAME (tests/architecture/test_system_actor_not_request_triggered.py).
STARTUP_STEP = "startup_replay"
ORIGIN = "startup:replay"
BATCH = 100

log = logging.getLogger("ogk.privacy.replay")


class JournalCoverageRefused(Exception):
    """The database is older than the deletion journal covers (``H < P``)."""

    def __init__(self) -> None:
        super().__init__(
            "the database is older than the deletion journal covers; restore a newer backup"
        )


@dataclass(frozen=True, slots=True)
class ReplayReport:
    replayed: int
    reconciled: int
    completed: int


@dataclass(frozen=True, slots=True)
class JournalStatus:
    entries: int
    pruned_through: int
    applied_seq: int
    to_replay: int


class ReplayJournal:
    def __init__(self, ctx: PrivacyContext, complete: Callable[[CancelToken], object]) -> None:
        self.ctx = ctx
        self._complete = complete

    def execute(self) -> ReplayReport:
        ctx = self.ctx
        contents = ctx.journal.read()  # MalformedJournal refuses the start
        applied = ctx.uow.run(lambda uow: ctx.deletions(uow).applied_seq(), write=False)
        if applied < contents.pruned_through:
            raise JournalCoverageRefused()
        run_at = ctx.clock.now()
        replayed = sum(
            1 for entry in contents.entries if ctx.uow.run(partial(self._replay, entry=entry))
        )
        before = ctx.uow.run(lambda uow: ctx.deletions(uow).in_progress_count(), write=False)
        self._complete(CancelToken())
        reconciled = self._reconcile()
        if contents.last_seq:
            ctx.uow.run(lambda uow: ctx.deletions(uow).raise_applied_seq(contents.last_seq))
        report = ReplayReport(replayed, reconciled, before)
        if replayed or reconciled:
            log.info(
                "journal replay",
                extra={
                    "job": STARTUP_STEP,
                    "count": replayed + reconciled,
                    "details": {
                        "actor": "SYSTEM",
                        "origin": ORIGIN,
                        "run_at": run_at.isoformat(),
                        "replayed_deletions": replayed,
                        "journaled_requests": reconciled,
                    },
                },
            )
        return report

    def status(self) -> JournalStatus:
        """Read-only counts for ``ogk privacy journal-status``."""
        ctx = self.ctx
        contents = ctx.journal.read()

        def read(uow: UnitOfWork) -> tuple[int, int]:
            deletions = ctx.deletions(uow)
            missing = sum(
                1 for e in contents.entries if not deletions.exists(e.deletion_request_id)
            )
            return deletions.applied_seq(), missing

        applied, missing = ctx.uow.run(read, write=False)
        return JournalStatus(len(contents.entries), contents.pruned_through, applied, missing)

    # ------------------------------------------------------------------ step 3
    def _replay(self, uow: UnitOfWork, *, entry: JournalEntry) -> bool:
        """True when the deletion was re-applied (the database lacked it)."""
        ctx = self.ctx
        deletions = ctx.deletions(uow)
        if deletions.exists(entry.deletion_request_id):
            return False
        now = ctx.clock.now()
        scope = ParentScope(entry.parent_id)
        child = entry.scope == DeletionScope.CHILD.value
        present = ctx.children.time_zone_of(uow, scope, entry.child_id) is not None
        request = dataclasses.replace(
            DeletionRequest.new(
                id=entry.deletion_request_id,
                parent_id=entry.parent_id,
                child_id=entry.child_id,
                scope=DeletionScope(entry.scope),
                range_start=entry.range_start,
                range_end=entry.range_end,
                now=entry.created_at,
            ),
            journal_seq=entry.seq,
        )
        tombstone = Tombstone(
            id=uuid.uuid4(),
            deletion_request_id=entry.deletion_request_id,
            child_id=entry.child_id,
            range_start=entry.range_start,
            range_end=entry.range_end or entry.created_at,
            end_local_date=entry.end_local_date,
            created_at=entry.created_at,
            end_day_cleared_at=entry.created_at if child else None,
        )
        devices: list[tuple[uuid.UUID, str]] = []
        if present and child:
            devices = ctx.begin_child_deletion(uow, entry.parent_id, entry.child_id, now)
            ctx.commands_eraser.delete_open(uow, [d for d, _ in devices])
            ctx.children.erase(uow, scope, entry.child_id, now)
        elif present:
            devices = [
                (d, s)
                for d, s in ctx.child_devices(uow, entry.parent_id, entry.child_id)
                if s != DELETION_PENDING
            ]
        instructions = [
            new_instruction(request.id, device_id, device_active=status == ACTIVE, now=now)
            for device_id, status in devices
        ]
        deletions.add(request, tombstone, instructions, idempotency_key=None, request_hash=None)
        if present:  # the parent is on record: the re-applied deletion is audited
            ctx.audit.record_household_change(
                uow,
                AuditContext.system(ORIGIN, now),
                parent_id=entry.parent_id,
                action="CHILD_DELETED" if child else "ACTIVITY_DELETION_REQUESTED",
                target_type="CHILD",
                target_id=entry.child_id,
                previous_value=None,
                new_value=None
                if child
                else {
                    "deletion_request_id": str(request.id),
                    "range_start": stamp(request.range_start),
                    "range_end": stamp(request.range_end),
                },
            )
        return True

    # ------------------------------------------------------------------ step 5
    def _reconcile(self) -> int:
        ctx = self.ctx
        reconciled = 0
        while True:
            pending = ctx.uow.run(lambda uow: ctx.deletions(uow).unjournaled(BATCH), write=False)
            if not pending:
                return reconciled
            for request, end_local_date in pending:
                journal(ctx, request, end_local_date)
                reconciled += 1
