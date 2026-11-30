"""Public interface of the ``households`` module.

Other modules may import only this module (research R-05, R-33). It answers two questions inside
the caller's unit of work: who owns a child, and which time zone the child lives in.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from ogk.modules.households.infrastructure.repositories import SqlChildRepository
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.value_objects import OwnerScope, ParentScope, TimeZone

__all__ = ["ChildDirectory", "SqlChildDirectory"]


class ChildDirectory(Protocol):
    def belongs_to(self, uow: UnitOfWork, scope: ParentScope, child_id: uuid.UUID) -> bool:
        """True if the child belongs to the scoped household (another household's: False)."""
        ...

    def time_zone_of(
        self, uow: UnitOfWork, scope: OwnerScope, child_id: uuid.UUID
    ) -> TimeZone | None: ...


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
