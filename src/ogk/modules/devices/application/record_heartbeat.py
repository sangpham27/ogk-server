"""``RecordHeartbeatState``: a heartbeat's status and usage (tasks T115; FR-027, FR-028, FR-093 -
FR-095; R-25, R-45; agent-sync-protocol §6).

- ``validate`` runs before anything is written, so one invalid entry refuses the whole heartbeat
  (422 ``VALIDATION_FAILED``) and nothing from it is stored, connectivity included. Every
  ``used_sec`` must lie in 0 - 86 400 (``details[].field`` names the entry: ``usage.used_sec`` or
  ``usage_backfill[i].used_sec``), and ``usage_backfill`` holds at most 7 entries (field
  ``usage_backfill``). The agent drops exactly the named entries and resends (R-45).
- ``record`` runs inside the caller's unit of work: ``device_status`` is overwritten, and usage is
  max-merged per ``(device, local_date)`` (the contract: "the server keeps the maximum value
  seen"; an agent restart reporting less never erases usage). Dates are the child's local dates;
  entries outside child-local today - 7 .. today + 1 are dropped silently and the rest is stored.
  Dates a privacy deletion covers are dropped the same way, except the deletion day while it is
  still today in the child's time zone (US8, T191; research R-90).
  Heartbeats are telemetry, not audited changes: no audit record, no client address needed.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field

from ogk.modules.devices.application.context import DevicesContext
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound, ValidationFailed
from ogk.shared.domain.value_objects import ParentScope

MAX_USED_SEC = 86_400
MAX_BACKFILL = 7
DAYS_BEFORE = 7
DAYS_AFTER = 1


@dataclass(frozen=True, slots=True)
class UsageReport:
    local_date: dt.date
    used_sec: int


@dataclass(frozen=True, slots=True)
class HeartbeatState:
    reported_state: str  # ACTIVE | LOCKED | QUOTA_LOCKED | SCHEDULE_LOCKED | IDLE
    applied_effective_revision: int
    agent_version: str
    usage: UsageReport
    backfill: tuple[UsageReport, ...] = ()


@dataclass(frozen=True, slots=True)
class RecordedHeartbeat:
    stored: tuple[dt.date, ...] = field(default=())
    dropped: tuple[dt.date, ...] = field(default=())


def _out_of_range(used_sec: int) -> bool:
    return not 0 <= used_sec <= MAX_USED_SEC


class RecordHeartbeatState:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    @staticmethod
    def validate(state: HeartbeatState) -> None:
        details = []
        if _out_of_range(state.usage.used_sec):
            details.append({"field": "usage.used_sec", "issue": "OUT_OF_RANGE"})
        if len(state.backfill) > MAX_BACKFILL:
            details.append({"field": "usage_backfill", "issue": "TOO_MANY_ENTRIES"})
        else:
            details += [
                {"field": f"usage_backfill[{i}].used_sec", "issue": "OUT_OF_RANGE"}
                for i, entry in enumerate(state.backfill)
                if _out_of_range(entry.used_sec)
            ]
        if details:
            raise ValidationFailed(details=details)

    def record(
        self,
        uow: UnitOfWork,
        *,
        device_id: uuid.UUID,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        state: HeartbeatState,
    ) -> RecordedHeartbeat:
        ctx = self._ctx
        zone = ctx.children.time_zone_of(uow, ParentScope(parent_id), child_id)
        if zone is None:
            raise NotFound()
        now = ctx.clock.now()
        today = now.astimezone(zone.zone).date()
        first, last = today - dt.timedelta(days=DAYS_BEFORE), today + dt.timedelta(days=DAYS_AFTER)
        kept: list[tuple[dt.date, int]] = []
        dropped: list[dt.date] = []
        for entry in (state.usage, *state.backfill):
            if first <= entry.local_date <= last:
                kept.append((entry.local_date, entry.used_sec))
            else:
                dropped.append(entry.local_date)
        # Dates a privacy deletion covers are dropped silently too, except the deletion day
        # while it is still today in the child's time zone (US8, R-90, FR-127).
        deleted = ctx.usage_tombstones.discarded_dates(
            uow, child_id, [d for d, _ in kept], zone.zone, now
        )
        if deleted:
            dropped += [d for d, _ in kept if d in deleted]
            kept = [(d, s) for d, s in kept if d not in deleted]
        usage = ctx.usage(uow)
        usage.report_status(
            device_id,
            reported_state=state.reported_state,
            applied_effective_revision=state.applied_effective_revision,
            at=now,
        )
        usage.merge_usage(device_id, child_id, kept, now)
        return RecordedHeartbeat(tuple(d for d, _ in kept), tuple(dropped))
