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
- The read model (T318; R-45) is computed in the same unit of work: the effective revision and
  the governing quotas from ``policies`` (``DevicePolicyFacts``), and the device's usage row for
  the child's current local date. ``remaining_today_sec`` is that day's quota (Saturday and
  Sunday: the weekend quota) in seconds minus the used seconds, floored at 0; granted extra time
  joins with User Story 6.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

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


WEEKEND = (5, 6)  # Saturday, Sunday (the schedule is Monday-first, FR-023)


@dataclass(frozen=True, slots=True)
class DeviceDetails:
    view: DeviceView
    online: bool
    latest_effective_revision: int
    used_today_sec: int | None
    remaining_today_sec: int | None


@dataclass(frozen=True, slots=True)
class ScreenTimeLine:
    device_id: uuid.UUID
    quota_sec: int
    granted_extra_sec: int
    used_sec: int
    remaining_sec: int
    stale: bool


def details(
    ctx: DevicesContext, uow: UnitOfWork, view: DeviceView, now: dt.datetime
) -> DeviceDetails:
    """The device's view and read model, inside the caller's unit of work."""
    device = view.device
    last = view.last_heartbeat_at
    facts = ctx.policy_facts.facts(uow, device_id=device.id, child_id=device.child_id)
    zone = ctx.children.time_zone_of(uow, ParentScope(device.parent_id), device.child_id)
    used: int | None = None
    remaining: int | None = None
    if zone is not None:
        today = now.astimezone(zone.zone).date()
        used = ctx.usage(uow).used_on(device.id, today)
        quota = facts.weekend_quota_min if today.weekday() in WEEKEND else facts.weekday_quota_min
        if quota is not None:
            start, end = local_day(today, zone.zone)
            granted = ctx.granted_time.granted_sec(uow, device.id, start, end)  # R-74, no cap
            remaining = max(0, quota * 60 + granted - (used or 0))
    return DeviceDetails(
        view,
        online=last is not None and now - last < ONLINE_WINDOW,
        latest_effective_revision=facts.effective_revision,
        used_today_sec=used,
        remaining_today_sec=remaining,
    )


def local_day(day: dt.date, zone: ZoneInfo) -> tuple[dt.datetime, dt.datetime]:
    """The UTC instants of ``day``'s first local instant and the next day's (DST-safe)."""

    def first(of: dt.date) -> dt.datetime:
        return dt.datetime.combine(of, dt.time(0), tzinfo=zone).astimezone(dt.UTC)

    return first(day), first(day + dt.timedelta(days=1))


def deactivate_in_transaction(
    ctx: DevicesContext, uow: UnitOfWork, device_id: uuid.UUID, origin: str
) -> None:
    """Let other modules close the device's open work inside this transaction (R-76)."""
    ctx.deactivation.on_deactivation(uow, device_id, origin)


def deactivate_after_commit(ctx: DevicesContext, uow: UnitOfWork, device_id: uuid.UUID) -> None:
    """Close the socket and tell the listeners, once and only if the transaction commits."""
    uow.on_commit(lambda: ctx.terminator.terminate(device_id))
    uow.on_commit(lambda: ctx.lifecycle.device_deactivated(device_id))


class DeviceQueries:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def get(self, scope: ParentScope, device_id: uuid.UUID) -> DeviceDetails:
        ctx = self._ctx

        def read(uow: UnitOfWork) -> DeviceDetails:
            view = ctx.devices(uow).view(scope.parent_id, device_id)
            if view is None:
                raise NotFound()
            return details(ctx, uow, view, ctx.clock.now())

        return ctx.uow.run(read, write=False)

    def list_for_child(
        self, scope: ParentScope, child_id: uuid.UUID, status: DeviceStatus | None
    ) -> list[DeviceDetails]:
        ctx = self._ctx
        statuses = DEFAULT_LIST if status is None else (status,)

        def read(uow: UnitOfWork) -> list[DeviceDetails] | None:
            if not ctx.children.belongs_to(uow, scope, child_id):
                return None
            now = ctx.clock.now()
            views = ctx.devices(uow).views_of_child(scope.parent_id, child_id, statuses)
            return [details(ctx, uow, v, now) for v in views]

        found = ctx.uow.run(read, write=False)
        if found is None:
            raise NotFound()
        return found

    def child_view_screen_time(
        self, parent_id: uuid.UUID, child_id: uuid.UUID
    ) -> tuple[dt.date, list[ScreenTimeLine]]:
        """Today's quota, granted extra time, used and remaining seconds per the child's own
        ACTIVE device (T217; FR-072, FR-028, the US9 gap), in the child's local time zone. The
        child-view token names its own child, so no household lookup gates this. Read-only."""
        ctx = self._ctx

        def read(uow: UnitOfWork) -> tuple[dt.date, list[ScreenTimeLine]]:
            now = ctx.clock.now()
            zone = ctx.children.time_zone_of(uow, ParentScope(parent_id), child_id)
            if zone is None:  # pragma: no cover - a child-view token implies a live child
                raise NotFound()
            today = now.astimezone(zone.zone).date()
            start, end = local_day(today, zone.zone)
            lines = []
            for view in ctx.devices(uow).views_of_child(
                parent_id, child_id, (DeviceStatus.ACTIVE,)
            ):
                device = view.device
                facts = ctx.policy_facts.facts(uow, device_id=device.id, child_id=child_id)
                quota_min = (
                    facts.weekend_quota_min
                    if today.weekday() in WEEKEND
                    else facts.weekday_quota_min
                )
                quota_sec = (quota_min or 0) * 60
                granted = ctx.granted_time.granted_sec(uow, device.id, start, end)
                used = ctx.usage(uow).used_on(device.id, today) or 0
                last = view.last_heartbeat_at
                lines.append(
                    ScreenTimeLine(
                        device_id=device.id,
                        quota_sec=quota_sec,
                        granted_extra_sec=granted,
                        used_sec=used,
                        remaining_sec=max(0, quota_sec + granted - used),
                        stale=not (last is not None and now - last < ONLINE_WINDOW),
                    )
                )
            return today, lines

        return ctx.uow.run(read, write=False)


Change = tuple[Device, str, Mapping[str, Any], Mapping[str, Any]]
"""The changed device, the audit action, and the audited previous and new values."""


PARENT_REASON = "PARENT"  # security_events.reason_code of a parent's revoke and removal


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
    after commit. A revoke or a removal is also a security event (FR-124, T395, research R-83):
    ``DEVICE_REVOKED`` or ``DEVICE_REMOVED``, the parent, the device, the request's address and
    reason code ``PARENT``, written in the same transaction (it rolls back with the change).
    """

    def write(uow: UnitOfWork) -> DeviceDetails:
        now = ctx.clock.now()
        devices = ctx.devices(uow)
        device = devices.find(scope.parent_id, device_id)
        if device is None:
            raise NotFound()
        changed, action, before, after = change(device, now)
        devices.save(changed)
        if deactivates:
            ctx.credentials(uow).revoke_all(device.id, now)
            if device.status is DeviceStatus.ACTIVE:  # a REVOKED device's commands are closed
                deactivate_in_transaction(ctx, uow, device.id, action)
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
        if deactivates:
            ctx.audit.record_security_event(
                uow,
                event_type=action,
                user_id=audit.actor_user_id,
                device_id=device.id,
                source_ip=audit.source_ip,
                reason_code=PARENT_REASON,
            )
        view = devices.view(scope.parent_id, device_id)
        assert view is not None
        return details(ctx, uow, view, now)

    return ctx.uow.run(write)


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
