"""Consumer-owned ports of the households module (research R-33; tasks T113).

- ``ChildPolicyInitializer``: called by ``CreateChild`` inside its unit of work, after the child
  row and its household record, to create the child's default policy v1 with its
  ``POLICY_CREATED`` record (FR-089, R-41). ``policies`` implements it, so ``households`` never
  imports ``policies``. Any failure propagates and rolls the whole creation back.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext


class ChildPolicyInitializer(Protocol):
    def initialize(
        self,
        uow: UnitOfWork,
        audit: AuditContext,
        *,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        age_band: str,
    ) -> None: ...
