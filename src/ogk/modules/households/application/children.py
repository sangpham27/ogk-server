"""Read and update child profiles (FR-012; tasks T074). Every access is household-scoped."""

from __future__ import annotations

import datetime as dt
import uuid

from ogk.modules.households.application.context import HouseholdsContext
from ogk.modules.households.domain.child import Child, ChildChanges
from ogk.modules.households.domain.errors import VersionConflict
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound
from ogk.shared.domain.value_objects import OwnerScope, ParentScope


class GetChild:
    def __init__(self, ctx: HouseholdsContext) -> None:
        self._ctx = ctx

    def execute(self, scope: OwnerScope, child_id: uuid.UUID) -> Child:
        child = self._ctx.uow.run(
            lambda uow: self._ctx.children(uow).get(scope, child_id), write=False
        )
        if child is None:
            raise NotFound()  # also for another household's child (NFR-004)
        return child


class ListChildren:
    def __init__(self, ctx: HouseholdsContext) -> None:
        self._ctx = ctx

    def execute(
        self, scope: ParentScope, *, after: tuple[dt.datetime, uuid.UUID] | None, limit: int
    ) -> tuple[list[Child], bool]:
        rows = self._ctx.uow.run(
            lambda uow: self._ctx.children(uow).page(scope, after, limit + 1), write=False
        )
        return rows[:limit], len(rows) > limit


class UpdateChild:
    """Optimistic concurrency: the caller names the version it read (409 when it moved on)."""

    def __init__(self, ctx: HouseholdsContext) -> None:
        self._ctx = ctx

    def execute(
        self, scope: ParentScope, child_id: uuid.UUID, changes: ChildChanges, *, version: int
    ) -> Child:
        ctx = self._ctx

        def update(uow: UnitOfWork) -> Child:
            children = ctx.children(uow)
            child = children.get(scope, child_id)
            if child is None:
                raise NotFound()
            if child.version != version:
                raise VersionConflict(child.version)
            if child.apply(changes, ctx.clock.now()) and not children.save(
                scope, child, expected_version=version
            ):
                raise VersionConflict(version + 1)  # pragma: no cover - serialized by the lock
            return child

        return ctx.uow.run(update)
