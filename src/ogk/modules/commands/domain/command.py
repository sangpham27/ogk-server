"""A remote command and its state machine (data-model.md §3.7; research R-72, R-73; FR-059,
FR-062, FR-115, FR-117, FR-120).

``transition`` is the only code that changes a status. Every caller persists its outcome with a
conditional update on the status it read, so a concurrent change wins once.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from ogk.modules.commands.domain.values import (
    ACKNOWLEDGED,
    CLOSED_BY_EXPIRY,
    CLOSED_BY_REMOVAL,
    CLOSED_BY_REVOKE,
    CLOSED_BY_SUPERSESSION,
    DELIVERED,
    EXECUTED,
    EXPIRED,
    FAILED,
    FAILURE_CODES,
    GRANT_EXTRA_TIME,
    LOCK_FAMILY,
    OPEN_STATUSES,
    PENDING,
    SUPERSEDED,
)

LOCK_TTL = dt.timedelta(minutes=10)


class InvalidResult(ValueError):
    """A result the contract does not allow (an unknown outcome, or a code that does not match
    it). No value of the result is kept in the message."""


@dataclass(frozen=True, slots=True)
class Command:
    id: uuid.UUID
    parent_id: uuid.UUID
    device_id: uuid.UUID
    type: str
    grant_minutes: int | None
    seq: int
    status: str
    origin: str
    created_at: dt.datetime
    expires_at: dt.datetime
    delivered_at: dt.datetime | None = None
    acknowledged_at: dt.datetime | None = None
    completed_at: dt.datetime | None = None
    failure_code: str | None = None
    closed_origin: str | None = None
    superseded_by_id: uuid.UUID | None = None
    issued_by_user_id: uuid.UUID | None = None
    child_request_id: uuid.UUID | None = None  # a grant for an approved child request (US10)

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES

    def is_due(self, now: dt.datetime) -> bool:
        """Open and past its expiry: ``EXPIRED`` for every read and use (lazy check)."""
        return self.is_open and self.expires_at <= now

    def effective(self, now: dt.datetime) -> Command:
        """The command as reads must show it at ``now``."""
        return _expire(self, CLOSED_BY_EXPIRY, self.expires_at) if self.is_due(now) else self


# ----------------------------------------------------------------------------- events
@dataclass(frozen=True, slots=True)
class Delivered:
    """The frame was written to the socket, or the command was returned in a heartbeat."""


@dataclass(frozen=True, slots=True)
class Acknowledged:
    """The agent durably queued the command."""


@dataclass(frozen=True, slots=True)
class Result:
    outcome: str
    failure_code: str | None = None

    def validate(self) -> None:
        if self.outcome == EXECUTED and self.failure_code is None:
            return
        if self.outcome == FAILED and self.failure_code in FAILURE_CODES:
            return
        raise InvalidResult("the result's outcome and failure code do not match the contract")


@dataclass(frozen=True, slots=True)
class Expired:
    origin: str

    def __post_init__(self) -> None:
        if self.origin not in (CLOSED_BY_EXPIRY, CLOSED_BY_REVOKE, CLOSED_BY_REMOVAL):
            raise ValueError("unknown closing origin for an expiry")


@dataclass(frozen=True, slots=True)
class Superseded:
    by: uuid.UUID


Event = Delivered | Acknowledged | Result | Expired | Superseded


@dataclass(frozen=True, slots=True)
class Outcome:
    command: Command
    changed: bool
    late: bool = False  # a result for an EXPIRED command: not applied, a security event


def _expire(command: Command, origin: str, at: dt.datetime) -> Command:
    return dataclasses.replace(command, status=EXPIRED, closed_origin=origin, completed_at=at)


def transition(command: Command, event: Event, now: dt.datetime) -> Outcome:
    """Apply ``event`` at ``now``; a move the machine does not allow returns the command as is."""
    if isinstance(event, Result):
        event.validate()
    if command.is_due(now) and not isinstance(event, Expired):
        expired = _expire(command, CLOSED_BY_EXPIRY, command.expires_at)
        return Outcome(expired, changed=True, late=isinstance(event, Result))
    if not command.is_open:
        late = isinstance(event, Result) and command.status == EXPIRED
        return Outcome(command, changed=False, late=late)
    moved = _move(command, event, now)
    return Outcome(moved or command, changed=moved is not None)


def _delivered(command: Command, _: Delivered, now: dt.datetime) -> Command | None:
    if command.status == PENDING:
        return dataclasses.replace(command, status=DELIVERED, delivered_at=now)
    return None  # a redelivery keeps the first delivery time


def _acknowledged(command: Command, _: Acknowledged, now: dt.datetime) -> Command | None:
    if command.status in (PENDING, DELIVERED):
        return dataclasses.replace(command, status=ACKNOWLEDGED, acknowledged_at=now)
    return None


def _result(command: Command, event: Result, now: dt.datetime) -> Command | None:
    return dataclasses.replace(
        command, status=event.outcome, failure_code=event.failure_code, completed_at=now
    )


def _expired(command: Command, event: Expired, now: dt.datetime) -> Command | None:
    if event.origin != CLOSED_BY_EXPIRY:
        return _expire(command, event.origin, now)
    if command.expires_at > now:
        return None  # not due yet
    return _expire(command, CLOSED_BY_EXPIRY, command.expires_at)


def _superseded(command: Command, event: Superseded, now: dt.datetime) -> Command | None:
    if command.type not in LOCK_FAMILY:
        return None  # grants are never superseded
    return dataclasses.replace(
        command,
        status=SUPERSEDED,
        closed_origin=CLOSED_BY_SUPERSESSION,
        superseded_by_id=event.by,
        completed_at=now,
    )


def _move(command: Command, event: Event, now: dt.datetime) -> Command | None:
    if isinstance(event, Delivered):
        return _delivered(command, event, now)
    if isinstance(event, Acknowledged):
        return _acknowledged(command, event, now)
    if isinstance(event, Result):
        return _result(command, event, now)
    if isinstance(event, Expired):
        return _expired(command, event, now)
    return _superseded(command, event, now)


def supersedes(new_type: str, old: Command) -> bool:
    """A new LOCK or UNLOCK closes every open LOCK or UNLOCK of the device (FR-115)."""
    return new_type in LOCK_FAMILY and old.type in LOCK_FAMILY and old.is_open


def expires_at_for(kind: str, created_at: dt.datetime, time_zone: ZoneInfo) -> dt.datetime:
    """LOCK and UNLOCK: 10 minutes. A grant: the next local midnight in the child's time zone,
    or, when that midnight does not exist (a DST jump at 00:00), the first instant after it."""
    if kind != GRANT_EXTRA_TIME:
        return created_at + LOCK_TTL
    following = created_at.astimezone(time_zone).date() + dt.timedelta(days=1)
    # For a local time inside a DST gap, zoneinfo (fold=0) uses the offset in force before the
    # jump, which maps to the instant of the jump: the first existing local instant.
    midnight = dt.datetime.combine(following, dt.time(0), tzinfo=time_zone)
    return midnight.astimezone(dt.UTC)
