"""The child's own policy, read through a child-view token (tasks T333; US3.23; FR-011, FR-031).

The token names the child, the device and the household; nothing in the request can point
elsewhere. The answer is the policy governing that device (its active override, otherwise the
child's policy) as stored: screen time, categories, SafeSearch and rules with their reasons, and
the exemptions with their label and purpose, the same list as the parent's (T138; FR-031,
FR-037, FR-110). Read-only: nothing is created or audited.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.application.queries import PolicyAtVersion, at_version, governing
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound


@dataclass(frozen=True, slots=True)
class ChildViewer:
    child_id: uuid.UUID
    device_id: uuid.UUID
    parent_id: uuid.UUID


class ChildViewPolicy:
    def __init__(self, ctx: PoliciesContext) -> None:
        self._ctx = ctx

    def execute(self, viewer: ChildViewer) -> PolicyAtVersion:
        def read(uow: UnitOfWork) -> PolicyAtVersion:
            policy, _ = governing(self._ctx, uow, viewer.child_id, viewer.device_id)
            if policy.parent_id != viewer.parent_id or policy.child_id != viewer.child_id:
                raise NotFound()
            return at_version(self._ctx, uow, policy, policy.current_version)

        return self._ctx.uow.run(read, write=False)
