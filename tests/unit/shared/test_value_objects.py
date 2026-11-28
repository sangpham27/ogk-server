"""Shared value objects (T024; research R-27, R-28)."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from ogk.shared.domain.errors import DomainError, InvalidValue
from ogk.shared.domain.value_objects import (
    ChildViewScope,
    DeviceScope,
    LocalDate,
    ParentScope,
    TimeZone,
    UtcInstant,
)

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-009")]


def test_owner_scopes_are_distinct_frozen_values() -> None:
    parent, child, device = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assert ParentScope(parent) == ParentScope(parent)
    assert ParentScope(parent) != ParentScope(uuid.uuid4())
    assert ChildViewScope(child_id=child, device_id=device).child_id == child
    assert DeviceScope(device_id=device, child_id=child).device_id == device
    with pytest.raises(AttributeError):
        ParentScope(parent).parent_id = uuid.uuid4()  # type: ignore[misc]


def test_utc_instant_requires_timezone_and_normalizes() -> None:
    with pytest.raises(InvalidValue):
        UtcInstant(dt.datetime(2026, 1, 1, 12, 0))  # naive
    plus7 = dt.timezone(dt.timedelta(hours=7))
    instant = UtcInstant(dt.datetime(2026, 1, 1, 19, 0, tzinfo=plus7))
    assert instant.value == dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.UTC)
    assert instant.isoformat() == "2026-01-01T12:00:00.000000Z"
    assert UtcInstant.parse("2026-01-01T12:00:00.000Z") == instant


def test_utc_instant_parse_rejects_non_utc_text() -> None:
    with pytest.raises(InvalidValue):
        UtcInstant.parse("2026-01-01T12:00:00+07:00")
    with pytest.raises(InvalidValue):
        UtcInstant.parse("not a date")


def test_local_date_roundtrip() -> None:
    assert str(LocalDate.parse("2026-11-29")) == "2026-11-29"
    with pytest.raises(InvalidValue):
        LocalDate.parse("2026-13-01")


def test_time_zone_validation_and_local_computations() -> None:
    tz = TimeZone("Asia/Ho_Chi_Minh")
    instant = UtcInstant(dt.datetime(2026, 11, 29, 18, 30, tzinfo=dt.UTC))  # 01:30 next day local
    assert tz.local_date(instant) == LocalDate(dt.date(2026, 11, 30))
    midnight = tz.next_local_midnight(instant)
    assert midnight.value == dt.datetime(2026, 11, 30, 17, 0, tzinfo=dt.UTC)
    with pytest.raises(InvalidValue):
        TimeZone("Mars/Olympus_Mons")


def test_next_local_midnight_across_dst() -> None:
    tz = TimeZone("Europe/Berlin")  # DST ends 2026-10-25 03:00 -> 02:00
    instant = UtcInstant(dt.datetime(2026, 10, 24, 22, 30, tzinfo=dt.UTC))  # 00:30 local, Oct 25
    midnight = tz.next_local_midnight(instant)
    assert midnight.value == dt.datetime(2026, 10, 25, 23, 0, tzinfo=dt.UTC)  # 25-hour day


def test_invalid_value_is_a_domain_error_with_code() -> None:
    error = InvalidValue("time_zone", "UNKNOWN_TIME_ZONE")
    assert isinstance(error, DomainError)
    assert error.code == "VALIDATION_FAILED"
    assert error.details == [{"field": "time_zone", "issue": "UNKNOWN_TIME_ZONE"}]
