"""The devices part of a child deletion's transaction (US8, T267; FR-016a, FR-079a; research
R-92), called by ``privacy`` inside its write unit of work.

``begin_child_deletion`` moves the child's ACTIVE devices to ``DELETION_PENDING`` (deletion-only
mode: they stay addressable for their ``CHILD`` instruction) and revokes the child's unused
pairing codes. It answers every device of the child with its status *before* the change, so the
caller instructs the ACTIVE ones and closes the others at once.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import select, update

from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.infrastructure.models import DeviceRow, EnrollmentCodeRow
from ogk.platform.db.uow import UnitOfWork


def begin_child_deletion(
    uow: UnitOfWork, parent_id: uuid.UUID, child_id: uuid.UUID, now: dt.datetime
) -> list[tuple[uuid.UUID, str]]:
    if not uow.is_write:
        raise RuntimeError("begin_child_deletion needs a write unit of work")
    session = uow.session
    devices = [
        (device_id, status)
        for device_id, status in session.execute(
            select(DeviceRow.id, DeviceRow.status)
            .where(DeviceRow.parent_id == parent_id, DeviceRow.child_id == child_id)
            .order_by(DeviceRow.id)
        ).all()
    ]
    session.execute(
        update(DeviceRow)
        .where(
            DeviceRow.parent_id == parent_id,
            DeviceRow.child_id == child_id,
            DeviceRow.status == DeviceStatus.ACTIVE.value,
        )
        .values(status=DeviceStatus.DELETION_PENDING.value, version=DeviceRow.version + 1)
    )
    session.execute(
        update(EnrollmentCodeRow)
        .where(
            EnrollmentCodeRow.parent_id == parent_id,
            EnrollmentCodeRow.child_id == child_id,
            EnrollmentCodeRow.consumed_at.is_(None),
            EnrollmentCodeRow.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    return devices
