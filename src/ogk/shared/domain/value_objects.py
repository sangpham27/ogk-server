"""Value objects shared by every module (research R-27, R-28). Standard library only."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ogk.shared.domain.errors import InvalidValue

ISO_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


@dataclass(frozen=True, slots=True)
class ParentScope:
    """Household scope: every query is restricted to ``parent_id`` (R-28)."""

    parent_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class ChildViewScope:
    child_id: uuid.UUID
    device_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class DeviceScope:
    device_id: uuid.UUID
    child_id: uuid.UUID


OwnerScope = ParentScope | ChildViewScope | DeviceScope


@dataclass(frozen=True, slots=True)
class UtcInstant:
    """A timezone-aware instant normalized to UTC; serialized as ISO-8601 with ``Z``."""

    value: dt.datetime

    def __post_init__(self) -> None:
        if self.value.tzinfo is None or self.value.utcoffset() is None:
            raise InvalidValue("instant", "TIMEZONE_REQUIRED")
        object.__setattr__(self, "value", self.value.astimezone(dt.UTC))

    @classmethod
    def parse(cls, text: str) -> UtcInstant:
        if not isinstance(text, str) or not text.endswith("Z"):
            raise InvalidValue("instant", "MUST_BE_UTC_RFC3339")
        try:
            parsed = dt.datetime.fromisoformat(text[:-1] + "+00:00")
        except ValueError:
            raise InvalidValue("instant", "INVALID_TIMESTAMP") from None
        return cls(parsed)

    def isoformat(self) -> str:
        return self.value.strftime(ISO_FORMAT)

    def __str__(self) -> str:
        return self.isoformat()


@dataclass(frozen=True, slots=True, order=True)
class LocalDate:
    value: dt.date

    @classmethod
    def parse(cls, text: str) -> LocalDate:
        try:
            return cls(dt.date.fromisoformat(text))
        except (TypeError, ValueError):
            raise InvalidValue("local_date", "INVALID_DATE") from None

    def __str__(self) -> str:
        return self.value.isoformat()


@dataclass(frozen=True, slots=True)
class TimeZone:
    """An IANA time zone name, validated against the tzdata database."""

    name: str

    def __post_init__(self) -> None:
        try:
            ZoneInfo(self.name)
        except (ZoneInfoNotFoundError, ValueError):
            raise InvalidValue("time_zone", "UNKNOWN_TIME_ZONE") from None

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.name)

    def local_date(self, instant: UtcInstant) -> LocalDate:
        return LocalDate(instant.value.astimezone(self.zone).date())

    def next_local_midnight(self, instant: UtcInstant) -> UtcInstant:
        """First local 00:00 strictly after ``instant`` (DST-aware), as UTC."""
        local = instant.value.astimezone(self.zone)
        next_day = local.date() + dt.timedelta(days=1)
        midnight = dt.datetime.combine(next_day, dt.time(0, 0), tzinfo=self.zone)
        return UtcInstant(midnight)

    def day_bounds(self, date: LocalDate) -> tuple[UtcInstant, UtcInstant]:
        """The UTC instants bounding one local calendar ``date``: the local 00:00 that opens it
        and the local 00:00 that opens the next day, inclusive start and exclusive end (same
        half-open convention as ``next_local_midnight``). DST-correct: a spring-forward day spans
        23 h, a fall-back day 25 h, and consecutive days are disjoint and contiguous."""
        next_day = date.value + dt.timedelta(days=1)
        start = dt.datetime.combine(date.value, dt.time(0, 0), tzinfo=self.zone)
        end = dt.datetime.combine(next_day, dt.time(0, 0), tzinfo=self.zone)
        return UtcInstant(start), UtcInstant(end)
