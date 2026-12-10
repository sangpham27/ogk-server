"""Consumer-owned ports of the households module (research R-33; tasks T113).

- ``ChildPolicyInitializer``: called by ``CreateChild`` inside its unit of work, after the child
  row and its household record, to create the child's default policy v1 with its
  ``POLICY_CREATED`` record (FR-089, R-41). ``policies`` implements it, so ``households`` never
  imports ``policies``. Any failure propagates and rolls the whole creation back.
- ``ChildTimeZoneChanged``: called by ``UpdateChild`` inside its unit of work when the child's
  time zone actually changed (T323). ``policies`` raises the effective revision of the child's
  ACTIVE devices by one, since their documents carry the zone the schedule is anchored to, and
  pushes ``policy.updated`` after the commit. A failure rolls the change back.
"""

from __future__ import annotations

import uuid
from typing import Protocol

from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext


class ChildTimeZoneChanged(Protocol):
    def time_zone_changed(
        self, uow: UnitOfWork, *, parent_id: uuid.UUID, child_id: uuid.UUID
    ) -> None: ...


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
