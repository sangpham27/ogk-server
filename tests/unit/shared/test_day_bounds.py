"""TimeZone.day_bounds (task T454; US11, FR-139): DST-correct UTC bounds of a local calendar day."""

from __future__ import annotations

import datetime as dt

from ogk.shared.domain.value_objects import LocalDate, TimeZone, UtcInstant


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> dt.datetime:
    return dt.datetime(year, month, day, hour, minute, tzinfo=dt.UTC)


def test_day_bounds_no_dst_zone() -> None:
    tz = TimeZone("Asia/Ho_Chi_Minh")  # fixed UTC+7
    start, end = tz.day_bounds(LocalDate(dt.date(2026, 1, 15)))
    assert start.value == utc(2026, 1, 14, 17)  # 00:00+07 == 17:00 UTC the previous day
    assert end.value == utc(2026, 1, 15, 17)
    assert end.value - start.value == dt.timedelta(hours=24)


def test_day_bounds_spring_forward_is_23_hours() -> None:
    tz = TimeZone("Europe/Berlin")  # DST begins 2026-03-29 02:00 -> 03:00
    start, end = tz.day_bounds(LocalDate(dt.date(2026, 3, 29)))
    assert start.value == utc(2026, 3, 28, 23)  # 00:00+01:00
    assert end.value == utc(2026, 3, 29, 22)  # 00:00+02:00 next day
    assert end.value - start.value == dt.timedelta(hours=23)


def test_day_bounds_fall_back_is_25_hours() -> None:
    tz = TimeZone("Europe/Berlin")  # DST ends 2026-10-25 03:00 -> 02:00
    start, end = tz.day_bounds(LocalDate(dt.date(2026, 10, 25)))
    assert start.value == utc(2026, 10, 24, 22)  # 00:00+02:00
    assert end.value == utc(2026, 10, 25, 23)  # 00:00+01:00 next day
    assert end.value - start.value == dt.timedelta(hours=25)


def test_consecutive_days_across_dst_are_disjoint_and_contiguous() -> None:
    tz = TimeZone("Europe/Berlin")
    before = tz.day_bounds(LocalDate(dt.date(2026, 3, 28)))
    across = tz.day_bounds(LocalDate(dt.date(2026, 3, 29)))
    after = tz.day_bounds(LocalDate(dt.date(2026, 3, 30)))
    # Each day's end is the next day's start: contiguous, half-open, no overlap or gap.
    assert before[1].value == across[0].value
    assert across[1].value == after[0].value
    assert before[0].value < before[1].value <= across[0].value < across[1].value


def test_day_bounds_returns_utc_instants() -> None:
    tz = TimeZone("Europe/Berlin")
    start, end = tz.day_bounds(LocalDate(dt.date(2026, 6, 1)))
    assert isinstance(start, UtcInstant)
    assert isinstance(end, UtcInstant)
