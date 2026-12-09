"""``RaiseForTimeZoneChange``: a child's time zone changed (task T323; edge case "Time zone
change"; FR-097; R-33, R-46).

Called by ``households.UpdateChild`` inside its unit of work. Every document of the child's
ACTIVE devices carries ``time_zone`` (the schedule bitmap is anchored to it), so each of those
devices is raised by exactly one, keeping its governing source (an override or the child
policy). A device without a state row is created at revision 1 first, as a publish does. After
the commit each raised device gets ``policy.updated``. REVOKED and REMOVED devices are never
listed, so never raised.
"""

from __future__ import annotations

import uuid
from functools import partial

from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.application.queries import governing
from ogk.modules.policies.domain.effective import PolicySource
from ogk.platform.db.uow import UnitOfWork


class RaiseForTimeZoneChange:
    def __init__(self, ctx: PoliciesContext) -> None:
        self._ctx = ctx

    def execute(self, uow: UnitOfWork, *, parent_id: uuid.UUID, child_id: uuid.UUID) -> None:
        ctx = self._ctx
        states = ctx.states(uow)
        revisions = ctx.system_revisions(uow)
        inputs = {
            "classification_revision": revisions.classification,
            "exemption_revision": revisions.exemptions,
        }
        now = ctx.clock.now()
        for device_id in sorted(ctx.devices.active_devices(uow, parent_id, child_id)):
            policy, _ = governing(ctx, uow, child_id, device_id)
            source = PolicySource(policy.id, policy.scope, policy.current_version)
            states.ensure(device_id, source, now=now, **inputs)
            states.bump([device_id], source, now=now, **inputs)
            state = states.get(device_id)
            if state is None:  # pragma: no cover - ensured above in this transaction
                raise RuntimeError("device policy state missing after the bump")
            uow.on_commit(partial(ctx.notifier.policy_updated, device_id, state.effective_revision))
