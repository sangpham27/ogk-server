"""``DeviceDirectory``: what other modules may know about a device (tasks T093; R-33, D1).

Read inside the caller's unit of work and always scoped to a household: another household's
device is reported missing. A device being deleted (``DELETION_PENDING``) is missing too, except
to the gateway's deletion-only mode (``include_deletion_pending``, US8, R-92).
``command_seq`` is the last command sequence number used for the device (the next is one more);
its first reader is User Story 6, through ``allocate_command_seq``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select, update

from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.infrastructure.models import DeviceRow, DeviceStatusRow
from ogk.platform.db.uow import UnitOfWork


@dataclass(frozen=True, slots=True)
class DeviceEntry:
    device_id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    status: str  # ACTIVE | REVOKED | REMOVED
    command_seq: int
    applied_effective_revision: int | None


class SqlDeviceDirectory:
    def device(
        self,
        uow: UnitOfWork,
        parent_id: uuid.UUID,
        device_id: uuid.UUID,
        *,
        include_deletion_pending: bool = False,
    ) -> DeviceEntry | None:
        query = (
            select(DeviceRow, DeviceStatusRow.applied_effective_revision)
            .outerjoin(DeviceStatusRow, DeviceStatusRow.device_id == DeviceRow.id)
            .where(DeviceRow.id == device_id, DeviceRow.parent_id == parent_id)
        )
        if not include_deletion_pending:
            query = query.where(DeviceRow.status != DeviceStatus.DELETION_PENDING.value)
        row = uow.session.execute(query).first()
        if row is None:
            return None
        device, applied = row
        return DeviceEntry(
            device_id=device.id,
            parent_id=device.parent_id,
            child_id=device.child_id,
            status=device.status,
            command_seq=device.command_seq,
            applied_effective_revision=applied,
        )

    def active_devices(
        self, uow: UnitOfWork, parent_id: uuid.UUID, child_id: uuid.UUID
    ) -> list[uuid.UUID]:
        return list(
            uow.session.scalars(
                select(DeviceRow.id)
                .where(
                    DeviceRow.parent_id == parent_id,
                    DeviceRow.child_id == child_id,
                    DeviceRow.status == DeviceStatus.ACTIVE.value,
                )
                .order_by(DeviceRow.id)
            )
        )


def child_has_device(
    uow: UnitOfWork, parent_id: uuid.UUID, child_id: uuid.UUID, device_id: uuid.UUID
) -> bool:
    """True if the household's device is enrolled for that child, in any status (T393; the
    parent's policy-history filter, research R-81). Another child's or household's: False."""
    found = uow.session.scalar(
        select(DeviceRow.id).where(
            DeviceRow.id == device_id,
            DeviceRow.parent_id == parent_id,
            DeviceRow.child_id == child_id,
        )
    )
    return found is not None


def child_owns_device(uow: UnitOfWork, child_id: uuid.UUID, device_id: uuid.UUID) -> bool:
    """True if the device is enrolled for that child, in any status (T455; the report's device
    filter, FR-142). Scoped by ``child_id`` only, which the caller has already validated as the
    scoped household's own child, so no ``parent_id`` is needed (and the child view has none)."""
    found = uow.session.scalar(
        select(DeviceRow.id).where(DeviceRow.id == device_id, DeviceRow.child_id == child_id)
    )
    return found is not None


def active_child_devices(uow: UnitOfWork, child_id: uuid.UUID) -> list[uuid.UUID]:
    """The child's ACTIVE devices in id order (T455; /child-view/screen-time, FR-072). Scoped by
    ``child_id`` only: the child view has no ``parent_id`` but its token names its own child."""
    return list(
        uow.session.scalars(
            select(DeviceRow.id)
            .where(DeviceRow.child_id == child_id, DeviceRow.status == DeviceStatus.ACTIVE.value)
            .order_by(DeviceRow.id)
        )
    )


def child_devices(
    uow: UnitOfWork, parent_id: uuid.UUID, child_id: uuid.UUID
) -> list[tuple[uuid.UUID, str]]:
    """Every device of the household's child still on record, with its status, in id order
    (US8; research R-89): a deletion instructs each one (ACTIVE) or closes it at once."""
    rows = uow.session.execute(
        select(DeviceRow.id, DeviceRow.status)
        .where(DeviceRow.parent_id == parent_id, DeviceRow.child_id == child_id)
        .order_by(DeviceRow.id)
    ).all()
    return [(device_id, status) for device_id, status in rows]


def allocate_command_seq(uow: UnitOfWork, parent_id: uuid.UUID, device_id: uuid.UUID) -> int | None:
    """The device's next command sequence number, taken inside the caller's write transaction
    (research R-69). None, and nothing changed, unless the device is the household's and ACTIVE:
    a revoke committed before this write wins (the US3 pattern)."""
    if not uow.is_write:
        raise RuntimeError("allocate_command_seq needs a write unit of work")
    return uow.session.execute(
        update(DeviceRow)
        .where(
            DeviceRow.id == device_id,
            DeviceRow.parent_id == parent_id,
            DeviceRow.status == DeviceStatus.ACTIVE.value,
        )
        .values(command_seq=DeviceRow.command_seq + 1)
        .returning(DeviceRow.command_seq)
    ).scalar_one_or_none()
