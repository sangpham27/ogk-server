"""Repository port for child profiles. Every method is scoped to a household (R-28)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Protocol

from ogk.modules.households.domain.child import Child
from ogk.shared.domain.value_objects import OwnerScope, ParentScope


class ChildRepository(Protocol):
    def get(self, scope: OwnerScope, child_id: uuid.UUID) -> Child | None:
        """The child if ``scope`` may see it; another household's child is simply absent."""
        ...

    def page(
        self, scope: ParentScope, after: tuple[dt.datetime, uuid.UUID] | None, limit: int
    ) -> list[Child]: ...

    def by_idempotency_key(self, scope: ParentScope, key: str) -> tuple[Child, bytes] | None:
        """The child created with ``key`` in this household, and the stored request hash."""
        ...

    def add(
        self, child: Child, *, idempotency_key: str | None, request_hash: bytes | None
    ) -> None: ...

    def save(self, scope: ParentScope, child: Child, *, expected_version: int) -> bool:
        """Conditional update; False if the stored version is no longer ``expected_version``."""
        ...
