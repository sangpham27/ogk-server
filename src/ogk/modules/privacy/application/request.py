"""``RequestActivityDeletion``: a parent deletes a child's activity data, all or a range
(FR-079, FR-080, FR-126, FR-128, FR-129; research R-89, R-93).

1. The caller resolved the client address first (503 before anything is written).
2. A read decides: the child is the household's (else 404); an earlier request with the same
   ``Idempotency-Key`` is returned as a replay (the caller compares the hash); the range is
   valid (else 422 naming the field).
3. One ``BEGIN IMMEDIATE`` transaction: the request (``ACTIVITY``, ``IN_PROGRESS``), its
   tombstone (``end_local_date`` = the child-local date of the end), one instruction per device
   of the child (ACTIVE → ``PENDING``; any other → ``UNCONFIRMABLE``) and one
   ``ACTIVITY_DELETION_REQUESTED`` household record holding identifiers and the range only.
4. After the commit, before the answer: the journal line (fsynced), then a short transaction
   storing its sequence. If the append fails the request stays committed and the answer is a
   plain 500; the start-up reconciliation journals it (R-93).
5. Then the agents are offered their instructions and the server deletion is kicked.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.privacy.application.context import PrivacyContext
from ogk.modules.privacy.application.repositories import IdempotencyKeyTaken
from ogk.modules.privacy.domain.deletion import (
    DeletionRange,
    DeletionRequest,
    DeletionScope,
    InvalidRange,
    Tombstone,
    new_instruction,
)
from ogk.modules.privacy.domain.journal import NewJournalEntry
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import InvalidValue, NotFound
from ogk.shared.domain.value_objects import ParentScope

ACTIVE = "ACTIVE"
DELETION_PENDING = "DELETION_PENDING"


@dataclass(frozen=True, slots=True)
class Requested:
    request: DeletionRequest
    replay_of: bytes | None = None
    """The stored request hash when this is a replay of an earlier request, otherwise None."""


class RequestActivityDeletion:
    def __init__(self, ctx: PrivacyContext) -> None:
        self.ctx = ctx

    def execute(
        self,
        scope: ParentScope,
        audit: AuditContext,
        child_id: uuid.UUID,
        range_start: dt.datetime | None,
        range_end: dt.datetime | None,
        *,
        idempotency_key: str | None,
        request_hash: bytes,
    ) -> Requested:
        ctx = self.ctx
        replay = ctx.uow.run(
            lambda uow: self._check(uow, scope, child_id, idempotency_key), write=False
        )
        if replay is not None:
            return replay
        try:
            requested = DeletionRange.requested(range_start, range_end, ctx.clock.now())
        except InvalidRange as invalid:
            raise InvalidValue(invalid.field, "INVALID_RANGE") from None
        try:
            done = ctx.uow.run(
                self._write(scope, audit, child_id, requested, idempotency_key, request_hash)
            )
        except IdempotencyKeyTaken:
            # The same key was used by a concurrent request that committed first.
            if idempotency_key is None:
                raise
            found = ctx.uow.run(
                lambda uow: ctx.deletions(uow).by_idempotency_key(scope.parent_id, idempotency_key),
                write=False,
            )
            if found is None:
                raise
            return Requested(found[0], replay_of=found[1] or b"")
        request, end_local_date, device_ids = done
        journaled = journal(ctx, request, end_local_date)
        ctx.notifier.post(device_ids)
        ctx.kick()
        return Requested(journaled)

    def _check(
        self,
        uow: UnitOfWork,
        scope: ParentScope,
        child_id: uuid.UUID,
        key: str | None,
    ) -> Requested | None:
        if not self.ctx.children.belongs_to(uow, scope, child_id):
            raise NotFound()
        if key is not None:
            found = self.ctx.deletions(uow).by_idempotency_key(scope.parent_id, key)
            if found is not None:
                return Requested(found[0], replay_of=found[1] or b"")
        return None

    def _write(  # noqa: PLR0917 - the request's parts, passed on from execute
        self,
        scope: ParentScope,
        audit: AuditContext,
        child_id: uuid.UUID,
        requested: DeletionRange,
        key: str | None,
        request_hash: bytes,
    ) -> Callable[[UnitOfWork], tuple[DeletionRequest, dt.date, list[uuid.UUID]]]:
        ctx = self.ctx

        def write(uow: UnitOfWork) -> tuple[DeletionRequest, dt.date, list[uuid.UUID]]:
            zone = ctx.children.time_zone_of(uow, scope, child_id)
            if zone is None:  # deleted since the read
                raise NotFound()
            now = ctx.clock.now()
            request = DeletionRequest.new(
                id=ctx.ids.new_id(),
                parent_id=scope.parent_id,
                child_id=child_id,
                scope=DeletionScope.ACTIVITY,
                range_start=requested.stored_start,
                range_end=requested.stored_end,
                now=now,
            )
            tombstone = Tombstone.create(
                id=ctx.ids.new_id(),
                deletion_request_id=request.id,
                child_id=child_id,
                range_start=requested.start,
                range_end=requested.end,
                time_zone=zone.zone,
                now=now,
            )
            devices = [
                (device_id, status)
                for device_id, status in ctx.child_devices(uow, scope.parent_id, child_id)
                if status != DELETION_PENDING
            ]
            instructions = [
                new_instruction(request.id, device_id, device_active=status == ACTIVE, now=now)
                for device_id, status in devices
            ]
            ctx.deletions(uow).add(
                request,
                tombstone,
                instructions,
                idempotency_key=key,
                request_hash=request_hash if key is not None else None,
            )
            ctx.audit.record_household_change(
                uow,
                audit,
                parent_id=scope.parent_id,
                action="ACTIVITY_DELETION_REQUESTED",
                target_type="CHILD",
                target_id=child_id,
                previous_value=None,
                new_value={
                    "deletion_request_id": str(request.id),
                    "range_start": _stamp(request.range_start),
                    "range_end": _stamp(request.range_end),
                },
            )
            pending = [i.device_id for i in instructions if i.is_open]
            return request, tombstone.end_local_date, pending

        return write


def journal(
    ctx: PrivacyContext, request: DeletionRequest, end_local_date: dt.date
) -> DeletionRequest:
    """Append the request's journal line (fsynced), then store its sequence (R-93)."""
    entry = ctx.journal.append(
        NewJournalEntry(
            scope=request.scope.value,
            deletion_request_id=request.id,
            parent_id=request.parent_id,
            child_id=request.child_id,
            range_start=request.range_start,
            range_end=request.range_end,
            end_local_date=end_local_date,
            created_at=request.created_at,
        )
    )
    ctx.uow.run(lambda uow: ctx.deletions(uow).record_journal_seq(request.id, entry.seq))
    return dataclasses.replace(request, journal_seq=entry.seq)


def _stamp(value: dt.datetime | None) -> str | None:
    """The contract's timestamp format (milliseconds, ``Z``), as the request shows the range."""
    if value is None:
        return None
    utc = value.astimezone(dt.UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"
