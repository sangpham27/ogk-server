"""Reading child requests (task T208; FR-066, FR-067, FR-135; research R-102; analysis H2).

Every read shows the status at ``now``: a pending request at 30 days is ``EXPIRED`` with
``decided_at = created_at + 30 d`` before the job persists it, and the status filter selects on
that derived status. A request shows its grant (the command and its effective status) once it
has one. A parent reads only the household's children; a deleted child is not found (NFR-004).
The child view reads its own child's requests from every device.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from ogk.modules.child_requests.application.context import ChildRequestsContext
from ogk.modules.child_requests.domain.request import ChildRequest
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound
from ogk.shared.domain.value_objects import ParentScope


@dataclass(frozen=True, slots=True)
class RequestView:
    request: ChildRequest
    grant: tuple[uuid.UUID, str] | None = None
    """The grant command's id and effective status, when the request has one."""


@dataclass(frozen=True, slots=True)
class PageQuery:
    status: str | None
    after: tuple[dt.datetime, uuid.UUID] | None
    limit: int


def views(
    ctx: ChildRequestsContext, uow: UnitOfWork, requests: list[ChildRequest], now: dt.datetime
) -> list[RequestView]:
    grants = ctx.grants.statuses(uow, [r.id for r in requests], now)
    return [RequestView(r.effective(now), grants.get(r.id)) for r in requests]


class ListRequests:
    """A parent's view of one child's requests, or the child view's own (``scope`` decides)."""

    def __init__(self, ctx: ChildRequestsContext) -> None:
        self._ctx = ctx

    def execute(
        self, scope: ParentScope, child_id: uuid.UUID, query: PageQuery
    ) -> tuple[list[RequestView], bool]:
        ctx = self._ctx

        def read(uow: UnitOfWork) -> tuple[list[RequestView], bool]:
            if not ctx.children.belongs_to(uow, scope, child_id):
                raise NotFound()
            now = ctx.clock.now()
            items, more = ctx.requests(uow).page(
                parent_id=scope.parent_id,
                child_id=child_id,
                status=query.status,
                now=now,
                after=query.after,
                limit=query.limit,
            )
            return views(ctx, uow, items, now), more

        return ctx.uow.run(read, write=False)


class GetRequest:
    def __init__(self, ctx: ChildRequestsContext) -> None:
        self._ctx = ctx

    def execute(self, scope: ParentScope, request_id: uuid.UUID) -> RequestView:
        ctx = self._ctx

        def read(uow: UnitOfWork) -> RequestView:
            request = ctx.requests(uow).get(request_id)
            if (
                request is None
                or request.parent_id != scope.parent_id
                or not ctx.children.belongs_to(uow, scope, request.child_id)
            ):
                raise NotFound()
            return views(ctx, uow, [request], ctx.clock.now())[0]

        return ctx.uow.run(read, write=False)


def read_view(ctx: ChildRequestsContext, request: ChildRequest) -> RequestView:
    """The view of a request just written (its grant read in a new unit of work)."""
    return ctx.uow.run(lambda uow: views(ctx, uow, [request], ctx.clock.now())[0], write=False)
