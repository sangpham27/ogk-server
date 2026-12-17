"""Deletion requests, device instructions, the requested range and tombstones (data-model.md
§3.10 and §3.6; research R-89, R-90, R-91; FR-079, FR-080, FR-082, FR-127, FR-128).

``transition`` is the only code that changes an instruction's status. Every caller persists its
outcome with a conditional update on the status it read, so a concurrent change wins once.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import uuid
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from ogk.modules.privacy.domain.values import CLOSED_INSTRUCTION_STATUSES

IN_PROGRESS = "IN_PROGRESS"
COMPLETED = "COMPLETED"
PENDING = "PENDING"
DELIVERED = "DELIVERED"
CONFIRMED = "CONFIRMED"
UNCONFIRMABLE = "UNCONFIRMABLE"

# A parent's clock a little ahead of the server's: an end up to this far in the future is
# clamped to now; further is refused (contract: range_end ≤ now).
RANGE_SKEW = dt.timedelta(minutes=5)


class DeletionScope(enum.StrEnum):
    ACTIVITY = "ACTIVITY"
    CHILD = "CHILD"


# ----------------------------------------------------------------------------- request
@dataclass(frozen=True, slots=True)
class DeletionRequest:
    id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    scope: DeletionScope
    range_start: dt.datetime | None
    range_end: dt.datetime | None
    server_status: str
    created_at: dt.datetime
    server_completed_at: dt.datetime | None = None
    journal_seq: int | None = None

    @classmethod
    def new(
        cls,
        *,
        id: uuid.UUID,  # noqa: A002 - the column's name
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        scope: DeletionScope,
        range_start: dt.datetime | None,
        range_end: dt.datetime | None,
        now: dt.datetime,
    ) -> DeletionRequest:
        return cls(
            id=id,
            parent_id=parent_id,
            child_id=child_id,
            scope=scope,
            range_start=range_start,
            range_end=range_end,
            server_status=IN_PROGRESS,
            created_at=now,
        )

    def complete(self, now: dt.datetime) -> DeletionRequest:
        """``IN_PROGRESS → COMPLETED``; nothing leaves ``COMPLETED``."""
        if self.server_status == COMPLETED:
            return self
        return dataclasses.replace(self, server_status=COMPLETED, server_completed_at=now)


# ----------------------------------------------------------------------------- instructions
@dataclass(frozen=True, slots=True)
class DeviceDeletionInstruction:
    id: uuid.UUID
    deletion_request_id: uuid.UUID
    device_id: uuid.UUID
    status: str
    delivered_at: dt.datetime | None = None
    confirmed_at: dt.datetime | None = None
    closed_at: dt.datetime | None = None

    @property
    def is_open(self) -> bool:
        return self.status not in CLOSED_INSTRUCTION_STATUSES


@dataclass(frozen=True, slots=True)
class Delivered:
    """The frame was written to the socket, or the instruction was listed in a heartbeat."""


@dataclass(frozen=True, slots=True)
class Confirmed:
    """The device confirmed it deleted its local copy (the agent's time is not kept, R-91)."""


@dataclass(frozen=True, slots=True)
class Unconfirmable:
    """The device was revoked or removed, or another instruction's confirmation revoked it."""


InstructionEvent = Delivered | Confirmed | Unconfirmable


def new_instruction(
    request_id: uuid.UUID, device_id: uuid.UUID, *, device_active: bool, now: dt.datetime
) -> DeviceDeletionInstruction:
    """``PENDING`` for an active device; a revoked or removed one can never confirm."""
    if device_active:
        return DeviceDeletionInstruction(uuid.uuid4(), request_id, device_id, PENDING)
    return DeviceDeletionInstruction(
        uuid.uuid4(), request_id, device_id, UNCONFIRMABLE, closed_at=now
    )


def transition(
    instruction: DeviceDeletionInstruction, event: InstructionEvent, now: dt.datetime
) -> DeviceDeletionInstruction:
    """The instruction after ``event``; a move the machine does not allow returns it unchanged."""
    if not instruction.is_open:
        return instruction
    match event:
        case Delivered():
            if instruction.status != PENDING:
                return instruction
            return dataclasses.replace(instruction, status=DELIVERED, delivered_at=now)
        case Confirmed():
            return dataclasses.replace(
                instruction, status=CONFIRMED, confirmed_at=now, closed_at=now
            )
        case Unconfirmable():
            return dataclasses.replace(instruction, status=UNCONFIRMABLE, closed_at=now)


@dataclass(frozen=True, slots=True)
class InstructionMessage:
    """What an agent receives for an open instruction (the contract's ``DeletionInstruction``):
    the range is the tombstone's, so "all data" has no start (R-91)."""

    instruction_id: uuid.UUID
    deletion_request_id: uuid.UUID
    child_id: uuid.UUID
    scope: str
    range_start: dt.datetime | None
    range_end: dt.datetime


@dataclass(frozen=True, slots=True)
class Confirmation:
    """The reply to a confirmation (Contract Pack v1.7.0 ``DeletionConfirmation``):
    ``CONFIRMED``, or ``UNCONFIRMABLE`` for an instruction that was already closed."""

    instruction_id: uuid.UUID
    status: str
    revoked: bool = False
    """This confirmation (of a ``CHILD`` instruction) revoked the device (R-91)."""


# ----------------------------------------------------------------------------- range
class InvalidRange(ValueError):
    """A range the contract forbids; ``field`` is the request field to name (no value kept)."""

    def __init__(self, field: str) -> None:
        super().__init__(f"invalid {field}")
        self.field = field


def _aware(value: dt.datetime | None, field: str) -> None:
    if value is not None and value.utcoffset() is None:
        raise InvalidRange(field)


@dataclass(frozen=True, slots=True)
class DeletionRange:
    """``stored_*``: what the request keeps (both NULL = all data); ``start``/``end``: the
    tombstone's range (``start`` NULL = from the beginning)."""

    stored_start: dt.datetime | None
    stored_end: dt.datetime | None
    start: dt.datetime | None
    end: dt.datetime

    @classmethod
    def requested(
        cls, range_start: dt.datetime | None, range_end: dt.datetime | None, now: dt.datetime
    ) -> DeletionRange:
        _aware(range_start, "range_start")
        _aware(range_end, "range_end")
        if range_start is None and range_end is None:
            return cls(None, None, None, now)
        end = now if range_end is None else range_end
        if end > now + RANGE_SKEW:
            raise InvalidRange("range_end")
        end = min(end, now)
        if range_start is not None and range_start >= end:
            raise InvalidRange("range_start")
        return cls(range_start, end, range_start, end)


# ----------------------------------------------------------------------------- tombstone
@dataclass(frozen=True, slots=True)
class Tombstone:
    id: uuid.UUID
    deletion_request_id: uuid.UUID | None
    child_id: uuid.UUID
    range_start: dt.datetime | None
    range_end: dt.datetime
    end_local_date: dt.date
    created_at: dt.datetime
    end_day_cleared_at: dt.datetime | None = None

    @classmethod
    def create(
        cls,
        *,
        id: uuid.UUID,  # noqa: A002 - the column's name
        deletion_request_id: uuid.UUID,
        child_id: uuid.UUID,
        range_start: dt.datetime | None,
        range_end: dt.datetime,
        time_zone: ZoneInfo,
        now: dt.datetime,
        end_day_cleared_at: dt.datetime | None = None,
    ) -> Tombstone:
        """``end_local_date`` is the child-local date of ``range_end``, fixed here (R-90)."""
        return cls(
            id=id,
            deletion_request_id=deletion_request_id,
            child_id=child_id,
            range_start=range_start,
            range_end=range_end,
            end_local_date=range_end.astimezone(time_zone).date(),
            created_at=now,
            end_day_cleared_at=end_day_cleared_at,
        )

    def covers(self, ts: dt.datetime) -> bool:
        """An event time in ``[range_start or the beginning, range_end]``."""
        return (self.range_start is None or self.range_start <= ts) and ts <= self.range_end

    def covers_date(self, local_date: dt.date, time_zone: ZoneInfo) -> bool:
        """From the local date of ``range_start`` (or the beginning) through ``end_local_date``."""
        first = (
            dt.date.min
            if self.range_start is None
            else self.range_start.astimezone(time_zone).date()
        )
        return first <= local_date <= self.end_local_date

    def discards_usage(self, local_date: dt.date, time_zone: ZoneInfo, now: dt.datetime) -> bool:
        """The usage-date rule (R-90, FR-127): every covered date is discarded, except the
        deletion day while it is still today in the child's time zone and not yet cleared."""
        if not self.covers_date(local_date, time_zone):
            return False
        return not (
            local_date == self.end_local_date
            and self.end_day_cleared_at is None
            and now.astimezone(time_zone).date() == self.end_local_date
        )

    def day_end_due(self, time_zone: ZoneInfo, now: dt.datetime) -> bool:
        """The deletion day has ended and its usage is still to be cleared (the day-end step)."""
        return (
            self.end_day_cleared_at is None
            and self.end_local_date < now.astimezone(time_zone).date()
        )
