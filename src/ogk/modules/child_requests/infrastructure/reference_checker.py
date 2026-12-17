"""Child requests' part of the device purge (FR-021a, FR-137; T431; research R-101).

``purge_removed_devices`` waits while a request names the device: the parent keeps a request's
history for 90 days after it ends (FR-078). The request goes through its own retention
(``retention_operational``, T209) or with a deleted child (``privacy_deletions``, T440).
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa

from ogk.modules.child_requests.infrastructure.models import ChildRequestRow
from ogk.platform.db.uow import UnitOfWork


class RequestReferences:
    @property
    def tables(self) -> tuple[str, ...]:
        return (ChildRequestRow.__tablename__,)

    def has_references(self, uow: UnitOfWork, device_id: uuid.UUID) -> bool:
        found = uow.session.execute(
            sa.select(ChildRequestRow.id).where(ChildRequestRow.device_id == device_id).limit(1)
        ).first()
        return found is not None
