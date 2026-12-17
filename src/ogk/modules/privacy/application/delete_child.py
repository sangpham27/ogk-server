"""``DeleteChild``: a parent deletes a child and all of the child's data (FR-079a, FR-130,
FR-131; research R-92; Contract Pack v1.7.0 ``deleteChild``).

1. The caller resolved the client address first (503 before anything is written).
2. One ``BEGIN IMMEDIATE`` transaction: the child must be the household's and not deleted (404,
   also for a repeat); ``children.deleted_at`` and the erased profile (``households``); a
   ``CHILD`` request with no range and its tombstone (no start, end = now, its day cleared at
   once: no usage of the child is kept at all); the child's ACTIVE devices → ``DELETION_PENDING``
   with a ``PENDING`` instruction each, the others ``UNCONFIRMABLE``; the child's unused pairing
   codes revoked (``devices``); the devices' open commands deleted (``commands``, through
   ``CommandsEraser``); one ``CHILD_DELETED`` household record with identifiers only.
3. After the commit: the journal line, the instructions offered to connected agents and the
   ``privacy_deletions`` job kicked, which deletes the server data in chunks.
"""

from __future__ import annotations

import datetime as dt
import uuid

from ogk.modules.privacy.application.context import PrivacyContext
from ogk.modules.privacy.application.request import ACTIVE, journal
from ogk.modules.privacy.domain.deletion import (
    DeletionRequest,
    DeletionScope,
    Tombstone,
    new_instruction,
)
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import NotFound
from ogk.shared.domain.value_objects import ParentScope


class DeleteChild:
    def __init__(self, ctx: PrivacyContext) -> None:
        self.ctx = ctx

    def execute(
        self, scope: ParentScope, audit: AuditContext, child_id: uuid.UUID
    ) -> DeletionRequest:
        ctx = self.ctx

        def write(uow: UnitOfWork) -> tuple[DeletionRequest, dt.date, list[uuid.UUID]]:
            zone = ctx.children.time_zone_of(uow, scope, child_id)
            if zone is None:  # another household's, deleted already, or never there
                raise NotFound()
            now = ctx.clock.now()
            request = DeletionRequest.new(
                id=ctx.ids.new_id(),
                parent_id=scope.parent_id,
                child_id=child_id,
                scope=DeletionScope.CHILD,
                range_start=None,
                range_end=None,
                now=now,
            )
            tombstone = Tombstone.create(
                id=ctx.ids.new_id(),
                deletion_request_id=request.id,
                child_id=child_id,
                range_start=None,
                range_end=now,
                time_zone=zone.zone,
                now=now,
                end_day_cleared_at=now,
            )
            devices = ctx.begin_child_deletion(uow, scope.parent_id, child_id, now)
            instructions = [
                new_instruction(request.id, device_id, device_active=status == ACTIVE, now=now)
                for device_id, status in devices
            ]
            ctx.commands_eraser.delete_open(uow, [device_id for device_id, _ in devices])
            if not ctx.children.erase(uow, scope, child_id, now):  # pragma: no cover - read above
                raise NotFound()
            ctx.deletions(uow).add(
                request, tombstone, instructions, idempotency_key=None, request_hash=None
            )
            ctx.audit.record_household_change(
                uow,
                audit,
                parent_id=scope.parent_id,
                action="CHILD_DELETED",
                target_type="CHILD",
                target_id=child_id,
                previous_value=None,
                new_value=None,
            )
            pending = [i.device_id for i in instructions if i.is_open]
            return request, tombstone.end_local_date, pending

        request, end_local_date, device_ids = ctx.uow.run(write)
        journaled = journal(ctx, request, end_local_date)
        ctx.notifier.post(device_ids)
        ctx.kick()
        return journaled
