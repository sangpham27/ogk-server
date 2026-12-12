"""Which policies an activity event may name (FR-051, US5.6; T148; research R-59).

A policy of the device's child, whatever its version, or an override of that device, a retired
one included. Another device's override, even of the same child, does not belong. One query,
inside the caller's unit of work, answers the whole set for a batch.
"""

from __future__ import annotations

import uuid

from sqlalchemy import and_, or_, select

from ogk.modules.policies.infrastructure.models import PolicyRow
from ogk.platform.db.uow import UnitOfWork


class PolicyMembership:
    def allowed_policy_ids(
        self, uow: UnitOfWork, *, child_id: uuid.UUID, device_id: uuid.UUID
    ) -> frozenset[uuid.UUID]:
        query = select(PolicyRow.id).where(
            PolicyRow.child_id == child_id,
            or_(
                PolicyRow.scope == "CHILD",
                and_(PolicyRow.scope == "DEVICE", PolicyRow.device_id == device_id),
            ),
        )
        return frozenset(uow.session.execute(query).scalars())
