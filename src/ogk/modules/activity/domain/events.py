"""Activity events and their per-event validation (FR-048 - FR-051, FR-055, FR-111; T149;
research R-24 revised, R-59 step 6; Contract Pack v1.4.1, agent-sync-protocol §7 and §10).

An event carries exactly seven fields. ``EventValidator.check`` decides one event: the first
failing check wins, in this order:

1. ``PROHIBITED_FIELD``: any key other than the seven;
2. ``MISSING_FIELD``: one of the seven is absent (or the event is not an object);
3. ``INVALID_TYPE``: not one of the nine types;
4. ``INVALID_SUBJECT``: the subject does not fit its type (executable name per FR-101,
   registrable domain per FR-102, or empty; at most 253 characters);
5. ``INVALID_DURATION``: not an integer in 0..86 400, or non-zero for a type other than
   ``app_stop``;
6. ``INVALID_TS``: not an RFC 3339 UTC timestamp;
7. ``TS_IN_FUTURE``: more than 5 minutes ahead of the server clock;
8. ``DISCARDED`` ``RETENTION_EXPIRED``: older than the 90-day retention window;
9. ``DEVICE_MISMATCH``, ``CHILD_MISMATCH``, ``UNKNOWN_POLICY``: not the authenticated device,
   not its child, or a policy neither of the child nor of the device.

``DISCARDED`` ``DELETED_RANGE`` is added by Story 8. The server never rewrites a value, and a
verdict never carries a value of the event: only an outcome, a reason and, when accepted, the
parsed event. No library message is used, so no input can leak into a reason.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

FIELDS = ("ts", "device_id", "child_id", "type", "subject", "duration_sec", "policy_id")
EVENT_TYPES = (
    "app_start",
    "app_stop",
    "domain_query",
    "blocked_app",
    "blocked_domain",
    "quota_warning",
    "locked",
    "unlock_request",
    "override_granted",
)
SUBJECT_MAX = 253
DURATION_MAX = 86_400
CLOCK_SKEW = dt.timedelta(minutes=5)
RETENTION = dt.timedelta(days=90)

_EXECUTABLE = frozenset({"app_start", "app_stop", "blocked_app"})
_DOMAIN = frozenset({"domain_query", "blocked_domain"})
_EXECUTABLE_OR_EMPTY = frozenset({"locked", "quota_warning"})
_EMPTY = frozenset({"unlock_request", "override_granted"})
_TIMESTAMP = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?(?:Z|\+00:00)"
)


class Outcome(StrEnum):
    ACCEPTED = "ACCEPTED"
    DUPLICATE = "DUPLICATE"
    DISCARDED = "DISCARDED"
    REJECTED = "REJECTED"


class Reason(StrEnum):
    PROHIBITED_FIELD = "PROHIBITED_FIELD"
    MISSING_FIELD = "MISSING_FIELD"
    DEVICE_MISMATCH = "DEVICE_MISMATCH"
    CHILD_MISMATCH = "CHILD_MISMATCH"
    INVALID_TYPE = "INVALID_TYPE"
    TS_IN_FUTURE = "TS_IN_FUTURE"
    INVALID_TS = "INVALID_TS"
    INVALID_DURATION = "INVALID_DURATION"
    INVALID_SUBJECT = "INVALID_SUBJECT"
    UNKNOWN_POLICY = "UNKNOWN_POLICY"
    RETENTION_EXPIRED = "RETENTION_EXPIRED"
    DELETED_RANGE = "DELETED_RANGE"


class NameRules(Protocol):
    """FR-101 and FR-102, as the policies and classification modules define them."""

    def is_executable(self, value: str) -> bool: ...

    def is_registrable_domain(self, value: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class DeviceFacts:
    """What the authenticated device may report: itself, its child, and the policies an event
    may name (the child's, any version, and the device's overrides, retired included)."""

    device_id: uuid.UUID
    child_id: uuid.UUID
    policy_ids: frozenset[uuid.UUID]


@dataclass(frozen=True, slots=True)
class ActivityEvent:
    """A valid event: the seven permitted fields, parsed, never rewritten."""

    ts: dt.datetime
    device_id: uuid.UUID
    child_id: uuid.UUID
    type: str
    subject: str
    duration_sec: int
    policy_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class Verdict:
    """``event`` when accepted; ``ts`` when discarded (its sync record keeps the time, for
    retention). Never a value of a rejected event."""

    outcome: Outcome
    reason: Reason | None = None
    event: ActivityEvent | None = None
    ts: dt.datetime | None = None


def _rejected(reason: Reason) -> Verdict:
    return Verdict(Outcome.REJECTED, reason)


def parse_timestamp(value: Any) -> dt.datetime | None:
    """An RFC 3339 timestamp in UTC (``Z`` or ``+00:00``, up to microseconds), or None."""
    if not isinstance(value, str):
        return None
    match = _TIMESTAMP.fullmatch(value)
    if match is None:
        return None
    year, month, day, hour, minute, second, fraction = match.groups()
    try:
        return dt.datetime(
            int(year),
            int(month),
            int(day),
            int(hour),
            int(minute),
            int(second),
            int((fraction or "0").ljust(6, "0")),
            tzinfo=dt.UTC,
        )
    except ValueError:
        return None


def parse_uuid(value: Any) -> uuid.UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


class EventValidator:
    def __init__(self, names: NameRules) -> None:
        self._names = names

    def check(self, raw: Any, facts: DeviceFacts, now: dt.datetime) -> Verdict:
        if not isinstance(raw, Mapping):
            return _rejected(Reason.MISSING_FIELD)
        reason = self._fields(raw) or self._values(raw)
        if reason is not None:
            return _rejected(reason)
        ts = parse_timestamp(raw["ts"])
        timing = self._timing(ts, now)
        if timing is not None or ts is None:
            return timing or _rejected(Reason.INVALID_TS)
        policy_id = parse_uuid(raw["policy_id"])
        reason = self._ownership(raw, policy_id, facts)
        if reason is not None or policy_id is None:
            return _rejected(reason or Reason.UNKNOWN_POLICY)
        event = ActivityEvent(
            ts=ts,
            device_id=facts.device_id,
            child_id=facts.child_id,
            type=raw["type"],
            subject=raw["subject"],
            duration_sec=raw["duration_sec"],
            policy_id=policy_id,
        )
        return Verdict(Outcome.ACCEPTED, event=event)

    @staticmethod
    def _fields(raw: Mapping[Any, Any]) -> Reason | None:
        if any(key not in FIELDS for key in raw):
            return Reason.PROHIBITED_FIELD
        if any(field not in raw for field in FIELDS):
            return Reason.MISSING_FIELD
        return None

    def _values(self, raw: Mapping[Any, Any]) -> Reason | None:
        kind = raw["type"]
        if not isinstance(kind, str) or kind not in EVENT_TYPES:
            return Reason.INVALID_TYPE
        subject = raw["subject"]
        if not isinstance(subject, str) or not self._subject_fits(kind, subject):
            return Reason.INVALID_SUBJECT
        if not self._duration_fits(kind, raw["duration_sec"]):
            return Reason.INVALID_DURATION
        return None

    @staticmethod
    def _timing(ts: dt.datetime | None, now: dt.datetime) -> Verdict | None:
        if ts is None:
            return _rejected(Reason.INVALID_TS)
        if ts > now + CLOCK_SKEW:
            return _rejected(Reason.TS_IN_FUTURE)
        if ts < now - RETENTION:
            return Verdict(Outcome.DISCARDED, Reason.RETENTION_EXPIRED, ts=ts)
        return None

    @staticmethod
    def _ownership(
        raw: Mapping[Any, Any], policy_id: uuid.UUID | None, facts: DeviceFacts
    ) -> Reason | None:
        if parse_uuid(raw["device_id"]) != facts.device_id:
            return Reason.DEVICE_MISMATCH
        if parse_uuid(raw["child_id"]) != facts.child_id:
            return Reason.CHILD_MISMATCH
        if policy_id is None or policy_id not in facts.policy_ids:
            return Reason.UNKNOWN_POLICY
        return None

    def _subject_fits(self, kind: str, subject: str) -> bool:
        if len(subject) > SUBJECT_MAX:
            return False
        if kind in _EMPTY:
            return subject == ""
        if kind in _EXECUTABLE_OR_EMPTY:
            return subject == "" or self._names.is_executable(subject)
        if kind in _EXECUTABLE:
            return self._names.is_executable(subject)
        return kind in _DOMAIN and self._names.is_registrable_domain(subject)

    @staticmethod
    def _duration_fits(kind: str, duration: Any) -> bool:
        if not isinstance(duration, int) or isinstance(duration, bool):
            return False
        if not 0 <= duration <= DURATION_MAX:
            return False
        return duration == 0 or kind == "app_stop"
