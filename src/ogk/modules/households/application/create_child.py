"""``CreateChild``: create a child profile, idempotently (FR-012; R-31; tasks T074).

With an ``Idempotency-Key``, the key and the request hash are stored on the row, so a retry after
a restart still finds them. A replay returns the child's *current* state; the caller compares the
stored hash with the incoming one and refuses a different body. The creation is audited in the
same transaction without any of the child's data (FR-073a). The default policy v1 and its
``POLICY_CREATED`` record join this transaction through the ``ChildPolicyInitializer`` port
(T113; FR-089, R-41): if any write fails, no child, policy or audit row remains.
"""

from __future__ import annotations

from dataclasses import dataclass

from ogk.modules.audit.public import CHANGED
from ogk.modules.households.application.context import HouseholdsContext
from ogk.modules.households.domain.child import Child
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.value_objects import ParentScope


@dataclass(frozen=True, slots=True)
class Created:
    child: Child
    replay_of: bytes | None = None
    """The stored request hash when this is a replay of an earlier create, otherwise None."""


class CreateChild:
    def __init__(self, ctx: HouseholdsContext) -> None:
        self._ctx = ctx

    def execute(
        self,
        scope: ParentScope,
        audit: AuditContext,
        *,
        display_name: str,
        age_band: str,
        time_zone: str,
        idempotency_key: str | None,
        request_hash: bytes,
    ) -> Created:
        ctx = self._ctx
        child = Child.create(
            child_id=ctx.ids.new_id(),
            parent_id=scope.parent_id,
            display_name=display_name,
            age_band=age_band,
            time_zone=time_zone,
            now=ctx.clock.now(),
        )

        def create(uow: UnitOfWork) -> Created:
            children = ctx.children(uow)
            if idempotency_key is not None:
                existing = children.by_idempotency_key(scope, idempotency_key)
                if existing is not None:
                    return Created(existing[0], replay_of=existing[1])
            children.add(
                child,
                idempotency_key=idempotency_key,
                request_hash=request_hash if idempotency_key is not None else None,
            )
            ctx.audit.record_household_change(
                uow,
                audit,
                parent_id=scope.parent_id,
                action="CHILD_CREATED",
                target_type="CHILD",
                target_id=child.id,
                previous_value=None,
                new_value={
                    "display_name": CHANGED,
                    "age_band": CHANGED,
                    "time_zone": CHANGED,
                    "version": child.version,
                },
            )
            ctx.policy_initializer.initialize(
                uow, audit, parent_id=scope.parent_id, child_id=child.id, age_band=child.age_band
            )
            return Created(child)

        return ctx.uow.run(create)
