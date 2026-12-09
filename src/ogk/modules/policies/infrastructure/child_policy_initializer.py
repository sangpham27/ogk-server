"""``policies``' implementation of ``households.ChildPolicyInitializer`` (tasks T113; R-33, R-41).

Bound once in ``ogk.bootstrap.PORT_BINDINGS``; constructed there with the policies context.
"""

from __future__ import annotations

import uuid

from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.application.default_policy import CreateDefaultChildPolicy
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext


class DefaultPolicyInitializer:
    def __init__(self, ctx: PoliciesContext) -> None:
        self._create = CreateDefaultChildPolicy(ctx)

    def initialize(
        self,
        uow: UnitOfWork,
        audit: AuditContext,
        *,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        age_band: str,
    ) -> None:
        self._create.execute(uow, audit, parent_id=parent_id, child_id=child_id, age_band=age_band)
