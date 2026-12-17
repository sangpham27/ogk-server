"""Privacy's part of the device purge (FR-021a, FR-128; T147; research R-91).

``purge_removed_devices`` waits while a deletion instruction names the device: the parent must
still be able to read the device's final status on the deletion request. The instructions go
with their request (CASCADE) when ``retention_privacy`` deletes it (R-95).
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa

from ogk.modules.privacy.infrastructure.models import DeletionInstructionRow
from ogk.platform.db.uow import UnitOfWork


class InstructionReferences:
    @property
    def tables(self) -> tuple[str, ...]:
        return (DeletionInstructionRow.__tablename__,)

    def has_references(self, uow: UnitOfWork, device_id: uuid.UUID) -> bool:
        found = uow.session.execute(
            sa.select(DeletionInstructionRow.id)
            .where(DeletionInstructionRow.device_id == device_id)
            .limit(1)
        ).first()
        return found is not None
