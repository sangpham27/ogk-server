"""The default child policy, created inside ``CreateChild``'s unit of work (tasks T113; FR-089;
R-41).

The child-scope ``policies`` row, version 1 with the default profile, and the ``POLICY_CREATED``
policy-audit record (the requesting parent and the request IP, ``previous_value`` NULL, the full
content as ``new_value``) are written in the caller's transaction: either the child exists with
its policy and both audit records, or none of them does. The child has no device yet, so no
revision is raised.
"""

from __future__ import annotations

import uuid

from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.domain.default_profile import default_profile
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext

CHILD = "CHILD"


class CreateDefaultChildPolicy:
    def __init__(self, ctx: PoliciesContext) -> None:
        self._ctx = ctx

    def execute(
        self,
        uow: UnitOfWork,
        audit: AuditContext,
        *,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        age_band: str,
    ) -> uuid.UUID:
        ctx = self._ctx
        content = default_profile(age_band)
        policy_id = ctx.ids.new_id()
        ctx.policies(uow).create(
            policy_id=policy_id,
            parent_id=parent_id,
            child_id=child_id,
            scope=CHILD,
            device_id=None,
            version_id=ctx.ids.new_id(),
            content=content,
            created_by=audit.actor_user_id,
            now=ctx.clock.now(),
        )
        ctx.audit.record_policy_change(
            uow,
            audit,
            parent_id=parent_id,
            child_id=child_id,
            policy_id=policy_id,
            device_id=None,
            action="POLICY_CREATED",
            policy_version=1,
            previous_value=None,
            new_value=content.to_dict(),
        )
        return policy_id
