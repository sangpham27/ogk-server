"""``IngestEventBatch``: store a device's event batch (tasks T150; US5.1 - US5.8; FR-051 -
FR-054, FR-113; research R-59 steps 5 - 8; Contract Pack v1.4.1, agent-sync-protocol §7).

The route has authenticated the device, applied the rate limit and checked the envelope (sizes,
unique ``event_id``s). Then, in **one** write unit of work (``BEGIN IMMEDIATE``, so concurrent
uploads of the same events run one after the other):

1. the device must still be ACTIVE: a revocation or removal that committed since authentication
   is 403 ``DEVICE_REVOKED`` and nothing is stored (revoke wins, as for policy publication);
2. every ``event_id`` already recorded for the device is ``DUPLICATE``, whatever its body;
3. every other event is validated (``EventValidator``) against the device, its child and the
   policies it may name;
4. an event that would be accepted but whose ``ts`` lies in a deleted range of its child
   (privacy tombstones, read once per batch) is ``DISCARDED`` ``DELETED_RANGE`` (US8, T413;
   research R-90), after the duplicate and retention checks;
5. accepted events are stored and their ``event_id``s recorded with the discarded ones.

The result is built only after the commit (FR-054). Events touch nothing else: no usage, quota,
policy or revision is read for writing, and nothing is pushed (FR-113).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ogk.modules.activity.application.context import ActivityContext
from ogk.modules.activity.domain.events import DeviceFacts, Outcome, Reason, Verdict
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import PermissionDenied

ACTIVE = "ACTIVE"


@dataclass(frozen=True, slots=True)
class Uploader:
    """The authenticated device."""

    device_id: uuid.UUID
    child_id: uuid.UUID
    parent_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class EventResult:
    event_id: uuid.UUID
    outcome: Outcome
    reason: Reason | None


@dataclass(frozen=True, slots=True)
class BatchResult:
    batch_id: uuid.UUID
    results: tuple[EventResult, ...]

    def _count(self, outcome: Outcome) -> int:
        return sum(1 for r in self.results if r.outcome is outcome)

    @property
    def accepted(self) -> int:
        return self._count(Outcome.ACCEPTED)

    @property
    def duplicate(self) -> int:
        return self._count(Outcome.DUPLICATE)

    @property
    def discarded(self) -> int:
        return self._count(Outcome.DISCARDED)

    @property
    def rejected(self) -> int:
        return self._count(Outcome.REJECTED)


def device_revoked() -> PermissionDenied:
    return PermissionDenied(
        code="DEVICE_REVOKED",
        message="This device was revoked. Enroll it again with a new pairing code.",
    )


class IngestEventBatch:
    def __init__(self, ctx: ActivityContext) -> None:
        self.ctx = ctx

    def execute(
        self,
        device: Uploader,
        batch_id: uuid.UUID,
        items: Sequence[tuple[uuid.UUID, Any]],
    ) -> BatchResult:
        ctx = self.ctx

        def write(uow: UnitOfWork) -> list[tuple[uuid.UUID, Verdict]]:
            entry = ctx.directory.device(uow, device.parent_id, device.device_id)
            if entry is None or entry.status != ACTIVE or entry.child_id != device.child_id:
                raise device_revoked()
            store = ctx.events(uow)
            known = store.known(device.device_id, [event_id for event_id, _ in items])
            facts = DeviceFacts(
                device_id=device.device_id,
                child_id=device.child_id,
                policy_ids=ctx.membership.allowed_policy_ids(
                    uow, child_id=device.child_id, device_id=device.device_id
                ),
            )
            now = ctx.clock.now()
            deleted = ctx.deleted_ranges(uow, device.child_id)  # once per batch
            verdicts = [
                (
                    event_id,
                    Verdict(Outcome.DUPLICATE)
                    if event_id in known
                    else _unless_deleted(ctx.validator.check(raw, facts, now), deleted),
                )
                for event_id, raw in items
            ]
            store.add(device.device_id, verdicts, received_at=now)
            return verdicts

        verdicts = ctx.uow.run(write)
        return BatchResult(
            batch_id=batch_id,
            results=tuple(EventResult(e, v.outcome, v.reason) for e, v in verdicts),
        )


def _unless_deleted(
    verdict: Verdict, deleted: Sequence[tuple[dt.datetime | None, dt.datetime]]
) -> Verdict:
    """An accepted event inside a deleted range is discarded, never stored (FR-082)."""
    if verdict.outcome is not Outcome.ACCEPTED or verdict.event is None or not deleted:
        return verdict
    ts = verdict.event.ts
    if any((start is None or start <= ts) and ts <= end for start, end in deleted):
        return Verdict(Outcome.DISCARDED, Reason.DELETED_RANGE, ts=ts)
    return verdict
