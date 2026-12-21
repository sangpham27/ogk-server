"""Public interface of the ``households`` module.

Other modules may import only this module (research R-05, R-33). It answers, inside the caller's
unit of work: who owns a child, which time zone the child lives in, and the child's own minimal
profile for the child view (FR-011). A deleted child is never found; ``erase`` deletes one
(US8, R-92).
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Protocol

from ogk.modules.households.infrastructure.repositories import SqlChildRepository
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.errors import NotFound
from ogk.shared.domain.value_objects import OwnerScope, ParentScope, TimeZone

__all__ = ["ChildDirectory", "ChildProfile", "SqlChildDirectory"]


@dataclass(frozen=True, slots=True)
class ChildProfile:
    """What the child view shows about the child: the display name and time zone only."""

    display_name: str
    time_zone: str


class ChildDirectory(Protocol):
    def belongs_to(self, uow: UnitOfWork, scope: ParentScope, child_id: uuid.UUID) -> bool:
        """True if the child belongs to the scoped household (another household's: False)."""
        ...

    def time_zone_of(
        self, uow: UnitOfWork, scope: OwnerScope, child_id: uuid.UUID
    ) -> TimeZone | None: ...

    def time_zone_for_child(
        self, uow: UnitOfWork, scope: OwnerScope, child_id: uuid.UUID
    ) -> TimeZone: ...

    def profile_of(
        self, uow: UnitOfWork, scope: OwnerScope, child_id: uuid.UUID
    ) -> ChildProfile | None: ...

    def erase(
        self, uow: UnitOfWork, scope: ParentScope, child_id: uuid.UUID, now: dt.datetime
    ) -> bool:
        """Delete the child in place (US8, R-92); False if not found. Write unit of work."""
        ...

    def deleted_children(self, uow: UnitOfWork, limit: int) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """Deleted children still on record, ``(child_id, parent_id)``, oldest first."""
        ...

    def purge_deleted(self, uow: UnitOfWork, child_id: uuid.UUID) -> bool:
        """Delete a deleted child's row (``purge_deleted_children``, R-92). Write unit of work."""
        ...


class SqlChildDirectory:
    def __init__(self, cipher: FieldCipher) -> None:
        self._cipher = cipher

    def belongs_to(self, uow: UnitOfWork, scope: ParentScope, child_id: uuid.UUID) -> bool:
        return SqlChildRepository(uow.session, self._cipher).get(scope, child_id) is not None

    def time_zone_of(
        self, uow: UnitOfWork, scope: OwnerScope, child_id: uuid.UUID
    ) -> TimeZone | None:
        child = SqlChildRepository(uow.session, self._cipher).get(scope, child_id)
        return None if child is None else child.time_zone

    def time_zone_for_child(
        self, uow: UnitOfWork, scope: OwnerScope, child_id: uuid.UUID
    ) -> TimeZone:
        """The child's IANA time zone for reporting (T455; FR-139). Unknown (or another
        household's, or a deleted) child: NotFound, so a report never leaks one exists."""
        zone = self.time_zone_of(uow, scope, child_id)
        if zone is None:
            raise NotFound()  # default NOT_FOUND: a report never reveals a child exists
        return zone

    def profile_of(
        self, uow: UnitOfWork, scope: OwnerScope, child_id: uuid.UUID
    ) -> ChildProfile | None:
        child = SqlChildRepository(uow.session, self._cipher).get(scope, child_id)
        if child is None:
            return None
        return ChildProfile(display_name=child.display_name, time_zone=child.time_zone.name)

    def erase(
        self, uow: UnitOfWork, scope: ParentScope, child_id: uuid.UUID, now: dt.datetime
    ) -> bool:
        return SqlChildRepository(uow.session, self._cipher).erase(scope, child_id, now)

    def deleted_children(self, uow: UnitOfWork, limit: int) -> list[tuple[uuid.UUID, uuid.UUID]]:
        return SqlChildRepository(uow.session, self._cipher).deleted_children(limit)

    def purge_deleted(self, uow: UnitOfWork, child_id: uuid.UUID) -> bool:
        return SqlChildRepository(uow.session, self._cipher).purge_deleted(child_id)
