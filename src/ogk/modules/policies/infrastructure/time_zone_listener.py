"""``policies``' implementation of ``households.ChildTimeZoneChanged`` (task T323; R-33).

Bound once in ``ogk.bootstrap.PORT_BINDINGS``; constructed there with the policies context.
"""

from __future__ import annotations

import uuid

from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.application.time_zone import RaiseForTimeZoneChange
from ogk.platform.db.uow import UnitOfWork


class PolicyTimeZoneListener:
    def __init__(self, ctx: PoliciesContext) -> None:
        self._raise = RaiseForTimeZoneChange(ctx)

    def time_zone_changed(
        self, uow: UnitOfWork, *, parent_id: uuid.UUID, child_id: uuid.UUID
    ) -> None:
        self._raise.execute(uow, parent_id=parent_id, child_id=child_id)
