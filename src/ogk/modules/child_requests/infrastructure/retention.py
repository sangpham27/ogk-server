"""Child requests' step of ``retention_operational`` (task T209; FR-078, FR-136; research R-101;
PRIVACY.md).

A resolved request (``APPROVED``, ``REJECTED`` or ``EXPIRED``) is deleted when its
``decided_at`` is more than 90 days ago; a pending request is never deleted here (the expiry job
resolves it first). Its grant keeps the command's own retention: the database sets
``remote_commands.child_request_id`` to NULL (ON DELETE SET NULL, migration 0010).
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import delete, select

from ogk.modules.child_requests.domain.request import RequestStatus
from ogk.modules.child_requests.infrastructure.models import ChildRequestRow
from ogk.platform.db.uow import UnitOfWork


class RequestRetention:
    log_key = "deleted_child_requests"

    def delete_some(self, uow: UnitOfWork, cutoff: dt.datetime, limit: int) -> int:
        ids = (
            select(ChildRequestRow.id)
            .where(
                ChildRequestRow.status != RequestStatus.PENDING.value,
                ChildRequestRow.decided_at < cutoff,
            )
            .limit(limit)
        )
        result = uow.session.execute(
            delete(ChildRequestRow)
            .where(ChildRequestRow.id.in_(ids))
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]
