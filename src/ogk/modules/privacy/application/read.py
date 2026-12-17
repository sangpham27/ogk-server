"""``ListDeletions`` and ``ReadDeletion``: the parent's view of a child's deletion requests with
each device's status (FR-080, FR-128; research R-89; US8.14).

Scoped to the household: another household's child or request is 404. A request stays readable
by its owner after its child is deleted (US8.14), until its retention (R-95).
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from ogk.modules.privacy.application.context import PrivacyContext
from ogk.modules.privacy.domain.deletion import DeletionRequest, DeviceDeletionInstruction
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound
from ogk.shared.domain.value_objects import ParentScope


@dataclass(frozen=True, slots=True)
class DeletionView:
    request: DeletionRequest
    instructions: tuple[DeviceDeletionInstruction, ...]


def view(ctx: PrivacyContext, uow: UnitOfWork, request: DeletionRequest) -> DeletionView:
    return DeletionView(request, tuple(ctx.deletions(uow).instructions(request.id)))


class ListDeletions:
    def __init__(self, ctx: PrivacyContext) -> None:
        self._ctx = ctx

    def execute(
        self,
        scope: ParentScope,
        child_id: uuid.UUID,
        *,
        after: tuple[dt.datetime, uuid.UUID] | None,
        limit: int,
    ) -> tuple[list[DeletionView], bool]:
        ctx = self._ctx

        def read(uow: UnitOfWork) -> tuple[list[DeletionView], bool]:
            if not ctx.children.belongs_to(uow, scope, child_id):
                raise NotFound()
            items, more = ctx.deletions(uow).page(
                scope.parent_id, child_id, after=after, limit=limit
            )
            return [view(ctx, uow, r) for r in items], more

        return ctx.uow.run(read, write=False)


class ReadDeletion:
    def __init__(self, ctx: PrivacyContext) -> None:
        self._ctx = ctx

    def execute(self, scope: ParentScope, deletion_id: uuid.UUID) -> DeletionView:
        ctx = self._ctx

        def read(uow: UnitOfWork) -> DeletionView:
            request = ctx.deletions(uow).get(scope.parent_id, deletion_id)
            if request is None:
                raise NotFound()
            return view(ctx, uow, request)

        return ctx.uow.run(read, write=False)


def read_view(ctx: PrivacyContext, request: DeletionRequest) -> DeletionView:
    """The view of a request just written (its instructions read in a new unit of work)."""
    return ctx.uow.run(lambda uow: view(ctx, uow, request), write=False)
