"""The parent's device management (T093; FR-021, FR-022, FR-022a; US2.15 - US2.19).

- Every use case is scoped to the parent: another household's device, or one of a deleted child
  (DELETION_PENDING), is 404 like a missing one (NFR-004).
- Rename needs the version the parent saw (409 VERSION_CONFLICT otherwise); a removed device
  cannot be renamed (409).
- Revoke: ACTIVE only (else 409, nothing changes); every credential is revoked in the same
  transaction. Remove: ACTIVE or REVOKED (a REMOVED device is 404); it also withdraws consent.
- After revoke and remove commit, the device's WebSocket is closed and the lifecycle listeners
  are told (``ports``); after a rollback neither happens.
- Each change is a household audit entry by the parent; device names only as ``"[changed]"``.
- Online is derived, never stored: a heartbeat in the last 180 s (FR-046; the WebSocket presence
  joins with User Story 3).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ogk.modules.audit.public import CHANGED
from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.domain.device import Device
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.domain.repositories import DeviceView
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import NotFound
from ogk.shared.domain.value_objects import ParentScope

ONLINE_WINDOW = dt.timedelta(seconds=180)
DEFAULT_LIST = (DeviceStatus.ACTIVE, DeviceStatus.REVOKED)


@dataclass(frozen=True, slots=True)
class DeviceDetails:
    view: DeviceView
    online: bool


def details(view: DeviceView, now: dt.datetime) -> DeviceDetails:
    last = view.last_heartbeat_at
    return DeviceDetails(view, online=last is not None and now - last < ONLINE_WINDOW)


def deactivate_after_commit(ctx: DevicesContext, uow: UnitOfWork, device_id: uuid.UUID) -> None:
    """Close the socket and tell the listeners, once and only if the transaction commits."""
    uow.on_commit(lambda: ctx.terminator.terminate(device_id))
    uow.on_commit(lambda: ctx.lifecycle.device_deactivated(device_id))


class DeviceQueries:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def get(self, scope: ParentScope, device_id: uuid.UUID) -> DeviceDetails:
        ctx = self._ctx
        view = ctx.uow.run(
            lambda uow: ctx.devices(uow).view(scope.parent_id, device_id), write=False
        )
        if view is None:
            raise NotFound()
        return details(view, ctx.clock.now())

    def list_for_child(
        self, scope: ParentScope, child_id: uuid.UUID, status: DeviceStatus | None
    ) -> list[DeviceDetails]:
        ctx = self._ctx
        statuses = DEFAULT_LIST if status is None else (status,)

        def read(uow: UnitOfWork) -> list[DeviceView] | None:
            if not ctx.children.belongs_to(uow, scope, child_id):
                return None
            return ctx.devices(uow).views_of_child(scope.parent_id, child_id, statuses)

        views = ctx.uow.run(read, write=False)
        if views is None:
            raise NotFound()
        now = ctx.clock.now()
        return [details(v, now) for v in views]


Change = tuple[Device, str, Mapping[str, Any], Mapping[str, Any]]
"""The changed device, the audit action, and the audited previous and new values."""


def change_device(
    ctx: DevicesContext,
    scope: ParentScope,
    audit: AuditContext,
    device_id: uuid.UUID,
    change: Callable[[Device, dt.datetime], Change],
    *,
    deactivates: bool,
) -> DeviceDetails:
    """One write transaction on one of the parent's devices, audited as done by the parent.

    ``deactivates``: every credential is revoked in the transaction, and the ports are called
    after commit.
    """

    def write(uow: UnitOfWork) -> DeviceView:
        now = ctx.clock.now()
        devices = ctx.devices(uow)
        device = devices.find(scope.parent_id, device_id)
        if device is None:
            raise NotFound()
        changed, action, before, after = change(device, now)
        devices.save(changed)
        if deactivates:
            ctx.credentials(uow).revoke_all(device.id, now)
            deactivate_after_commit(ctx, uow, device.id)
        ctx.audit.record_household_change(
            uow,
            audit,
            parent_id=device.parent_id,
            action=action,
            target_type="DEVICE",
            target_id=device.id,
            previous_value=before,
            new_value=after,
        )
        view = devices.view(scope.parent_id, device_id)
        assert view is not None
        return view

    return details(ctx.uow.run(write), ctx.clock.now())


class RenameDevice:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def execute(
        self,
        scope: ParentScope,
        audit: AuditContext,
        device_id: uuid.UUID,
        *,
        name: str,
        version: int,
    ) -> DeviceDetails:
        def rename(device: Device, _now: dt.datetime) -> Change:
            renamed = device.rename(name, expected_version=version)
            return renamed, "DEVICE_RENAMED", {"name": CHANGED}, {"name": CHANGED}

        return change_device(self._ctx, scope, audit, device_id, rename, deactivates=False)


class RevokeDevice:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def execute(
        self, scope: ParentScope, audit: AuditContext, device_id: uuid.UUID
    ) -> DeviceDetails:
        def revoke(device: Device, now: dt.datetime) -> Change:
            revoked = device.revoke(now)
            before, after = {"status": device.status.value}, {"status": revoked.status.value}
            return revoked, "DEVICE_REVOKED", before, after

        return change_device(self._ctx, scope, audit, device_id, revoke, deactivates=True)


class RemoveDevice:
    """Removal also withdraws the parent's consent for the device (FR-016a, FR-021)."""

    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def execute(self, scope: ParentScope, audit: AuditContext, device_id: uuid.UUID) -> None:
        def remove(device: Device, now: dt.datetime) -> Change:
            removed = device.remove(now)
            before = {"status": device.status.value}
            after = {"status": removed.status.value, "consent": "WITHDRAWN"}
            return removed, "DEVICE_REMOVED", before, after

        change_device(self._ctx, scope, audit, device_id, remove, deactivates=True)
