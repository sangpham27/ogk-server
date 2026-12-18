"""Child requests' part of a child deletion, for ``privacy.ChildRequestsEraser`` (task T440;
FR-079a, FR-137; research R-92, R-101).

``privacy_deletions`` deletes a deleted child's requests in chunks, before the devices'
commands, so no grant is left naming a request that is gone. An activity-data deletion does not
call it: requests are not activity data (R-26).
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, select

from ogk.modules.child_requests.infrastructure.models import ChildRequestRow
from ogk.platform.db.uow import UnitOfWork


class ChildRequestsPrivacyEraser:
    def delete_some(self, uow: UnitOfWork, child_id: uuid.UUID, limit: int) -> int:
        ids = select(ChildRequestRow.id).where(ChildRequestRow.child_id == child_id).limit(limit)
        result = uow.session.execute(
            delete(ChildRequestRow)
            .where(ChildRequestRow.id.in_(ids))
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]
