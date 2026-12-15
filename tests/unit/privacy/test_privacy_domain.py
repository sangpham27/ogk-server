"""The privacy domain (task T179; FR-079, FR-080, FR-082, FR-127, FR-128; data-model.md §3.10
and §3.6; research R-89, R-90, R-91).

- scopes ``ACTIVITY`` and ``CHILD``; a request moves ``IN_PROGRESS → COMPLETED`` only;
- an instruction moves ``PENDING → DELIVERED → CONFIRMED`` (an open one may be confirmed at
  once), ``PENDING | DELIVERED → UNCONFIRMABLE``; nothing leaves ``CONFIRMED`` or
  ``UNCONFIRMABLE``; ``closed_at`` is set exactly when it closes (data-model.md
  ``device_deletion_instructions.status`` and ``device_deletion_instructions.closed_at``);
- the requested range: ``range_start < range_end ≤ now`` (a parent clock a little ahead is
  clamped to now), both omitted = all data up to now, ``range_end`` alone = from the beginning;
- the usage-date rule (R-90, FR-127) and ``end_local_date`` fixed at creation.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import types
import uuid
from zoneinfo import ZoneInfo

import pytest

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-079", "FR-080", "FR-082", "FR-127")]

NOW = dt.datetime(2026, 12, 15, 10, 0, tzinfo=dt.UTC)
UTC = ZoneInfo("UTC")
CHILD = uuid.UUID("11111111-1111-4111-8111-111111111111")


@pytest.fixture
def d() -> types.ModuleType:
    from ogk.modules.privacy.domain import deletion  # noqa: PLC0415 - absent until T186

    return deletion


def instruction(d: types.ModuleType, status: str = "PENDING") -> object:
    fresh = d.new_instruction(uuid.uuid4(), uuid.uuid4(), device_active=True, now=NOW)
    if status == "PENDING":
        return fresh
    if status == "DELIVERED":
        return d.transition(fresh, d.Delivered(), NOW)
    if status == "CONFIRMED":
        return d.transition(fresh, d.Confirmed(), NOW)
    return d.transition(fresh, d.Unconfirmable(), NOW)


# ----------------------------------------------------------------------------- vocabulary
def test_the_scopes_and_statuses_are_the_contracts(d: types.ModuleType) -> None:
    assert tuple(d.DeletionScope) == (d.DeletionScope.ACTIVITY, d.DeletionScope.CHILD)
    assert [s.value for s in d.DeletionScope] == ["ACTIVITY", "CHILD"]
    with pytest.raises(ValueError, match="ACCOUNT"):
        d.DeletionScope("ACCOUNT")


def test_a_request_moves_from_in_progress_to_completed_only(d: types.ModuleType) -> None:
    request = d.DeletionRequest.new(
        id=uuid.uuid4(),
        parent_id=uuid.uuid4(),
        child_id=CHILD,
        scope=d.DeletionScope.ACTIVITY,
        range_start=None,
        range_end=None,
        now=NOW,
    )
    assert (request.server_status, request.server_completed_at) == ("IN_PROGRESS", None)
    later = NOW + dt.timedelta(minutes=3)
    done = request.complete(later)
    assert (done.server_status, done.server_completed_at) == ("COMPLETED", later)
    assert done.complete(later + dt.timedelta(hours=1)) == done  # nothing leaves COMPLETED


# ----------------------------------------------------------------------------- instructions
def test_a_new_instruction_is_pending_for_an_active_device_else_unconfirmable(
    d: types.ModuleType,
) -> None:
    active = d.new_instruction(uuid.uuid4(), uuid.uuid4(), device_active=True, now=NOW)
    assert (active.status, active.closed_at, active.confirmed_at) == ("PENDING", None, None)
    gone = d.new_instruction(uuid.uuid4(), uuid.uuid4(), device_active=False, now=NOW)
    assert (gone.status, gone.closed_at, gone.confirmed_at) == ("UNCONFIRMABLE", NOW, None)


@pytest.mark.parametrize(
    ("start", "event", "expected"),
    [
        ("PENDING", "Delivered", "DELIVERED"),
        ("PENDING", "Confirmed", "CONFIRMED"),
        ("DELIVERED", "Confirmed", "CONFIRMED"),
        ("PENDING", "Unconfirmable", "UNCONFIRMABLE"),
        ("DELIVERED", "Unconfirmable", "UNCONFIRMABLE"),
        ("DELIVERED", "Delivered", "DELIVERED"),
    ],
)
def test_the_allowed_moves(d: types.ModuleType, start: str, event: str, expected: str) -> None:
    before = instruction(d, start)
    at = NOW + dt.timedelta(minutes=5)
    after = d.transition(before, getattr(d, event)(), at)
    assert after.status == expected
    closed = expected in {"CONFIRMED", "UNCONFIRMABLE"}
    assert after.closed_at == (at if closed else None)
    assert after.confirmed_at == (at if expected == "CONFIRMED" else None)
    if start == "DELIVERED" and event == "Delivered":
        assert after == before  # a redelivery keeps the first time


@pytest.mark.parametrize("start", ["CONFIRMED", "UNCONFIRMABLE"])
@pytest.mark.parametrize("event", ["Delivered", "Confirmed", "Unconfirmable"])
def test_nothing_leaves_a_closed_instruction(d: types.ModuleType, start: str, event: str) -> None:
    before = instruction(d, start)
    assert d.transition(before, getattr(d, event)(), NOW + dt.timedelta(days=1)) == before


def test_a_delivery_records_its_time_once(d: types.ModuleType) -> None:
    delivered = d.transition(instruction(d), d.Delivered(), NOW)
    assert delivered.delivered_at == NOW
    again = d.transition(delivered, d.Delivered(), NOW + dt.timedelta(minutes=1))
    assert again.delivered_at == NOW


# ----------------------------------------------------------------------------- range
def test_both_bounds_omitted_means_all_data_up_to_now(d: types.ModuleType) -> None:
    r = d.DeletionRange.requested(None, None, NOW)
    assert (r.stored_start, r.stored_end) == (None, None)
    assert (r.start, r.end) == (None, NOW)


def test_an_end_alone_means_from_the_beginning(d: types.ModuleType) -> None:
    end = NOW - dt.timedelta(days=2)
    r = d.DeletionRange.requested(None, end, NOW)
    assert (r.stored_start, r.stored_end, r.start, r.end) == (None, end, None, end)


def test_a_start_alone_ends_now_and_the_end_is_stored(d: types.ModuleType) -> None:
    start = NOW - dt.timedelta(days=2)
    r = d.DeletionRange.requested(start, None, NOW)
    assert (r.stored_start, r.stored_end, r.start, r.end) == (start, NOW, start, NOW)


def test_a_full_range_is_kept_as_given(d: types.ModuleType) -> None:
    start, end = NOW - dt.timedelta(days=3), NOW - dt.timedelta(days=1)
    r = d.DeletionRange.requested(start, end, NOW)
    assert (r.stored_start, r.stored_end, r.start, r.end) == (start, end, start, end)


def test_an_end_a_little_ahead_of_the_server_clock_is_clamped_to_now(d: types.ModuleType) -> None:
    r = d.DeletionRange.requested(None, NOW + d.RANGE_SKEW, NOW)
    assert (r.stored_end, r.end) == (NOW, NOW)


@pytest.mark.parametrize(
    ("start", "end", "field"),
    [
        (None, NOW + dt.timedelta(minutes=5, seconds=1), "range_end"),  # beyond the skew
        (NOW - dt.timedelta(hours=1), NOW - dt.timedelta(hours=1), "range_start"),  # equal
        (NOW - dt.timedelta(hours=1), NOW - dt.timedelta(hours=2), "range_start"),  # reversed
        (NOW + dt.timedelta(minutes=1), None, "range_start"),  # a start alone after now
        (NOW, None, "range_start"),  # a start alone at now: an empty range
        (dt.datetime(2026, 12, 14, 10, 0), None, "range_start"),  # naive
        (None, dt.datetime(2026, 12, 14, 10, 0), "range_end"),  # naive
    ],
)
def test_a_range_the_contract_forbids_is_refused_naming_the_field(
    d: types.ModuleType, start: dt.datetime | None, end: dt.datetime | None, field: str
) -> None:
    with pytest.raises(d.InvalidRange) as refused:
        d.DeletionRange.requested(start, end, NOW)
    assert refused.value.field == field
    assert str(start) not in str(refused.value)  # no value in the message


def test_the_skew_is_five_minutes(d: types.ModuleType) -> None:
    assert dt.timedelta(minutes=5) == d.RANGE_SKEW


# ----------------------------------------------------------------------------- tombstone
def tombstone(
    d: types.ModuleType,
    start: dt.datetime | None,
    end: dt.datetime,
    tz: ZoneInfo,
    *,
    cleared: dt.datetime | None = None,
) -> object:
    return d.Tombstone.create(
        id=uuid.uuid4(),
        deletion_request_id=uuid.uuid4(),
        child_id=CHILD,
        range_start=start,
        range_end=end,
        time_zone=tz,
        now=NOW,
        end_day_cleared_at=cleared,
    )


@pytest.mark.parametrize(
    ("end", "zone", "expected"),
    [
        (dt.datetime(2026, 12, 15, 10, 0, tzinfo=dt.UTC), "UTC", dt.date(2026, 12, 15)),
        # UTC+14: already the next day
        (
            dt.datetime(2026, 12, 15, 10, 0, tzinfo=dt.UTC),
            "Pacific/Kiritimati",
            dt.date(2026, 12, 16),
        ),
        # UTC-12: still the previous day
        (dt.datetime(2026, 12, 15, 10, 0, tzinfo=dt.UTC), "Etc/GMT+12", dt.date(2026, 12, 14)),
        # New York, the night the clocks go back (01:30 happens twice): 05:30 UTC = 01:30 EDT
        (dt.datetime(2026, 11, 1, 5, 30, tzinfo=dt.UTC), "America/New_York", dt.date(2026, 11, 1)),
        # ... and 03:59 UTC is still 31 October (23:59 EDT)
        (dt.datetime(2026, 11, 1, 3, 59, tzinfo=dt.UTC), "America/New_York", dt.date(2026, 10, 31)),
        # Spring forward: 07:00 UTC = 03:00 EDT on 8 March
        (dt.datetime(2026, 3, 8, 7, 0, tzinfo=dt.UTC), "America/New_York", dt.date(2026, 3, 8)),
    ],
)
def test_end_local_date_is_the_child_local_date_of_the_end(
    d: types.ModuleType, end: dt.datetime, zone: str, expected: dt.date
) -> None:
    assert tombstone(d, None, end, ZoneInfo(zone)).end_local_date == expected


def test_end_local_date_is_fixed_at_creation(d: types.ModuleType) -> None:
    t = tombstone(d, None, NOW, ZoneInfo("Pacific/Kiritimati"))
    moved = d.Tombstone.covers_date
    # Later reads use the stored date whatever the child's time zone becomes.
    assert t.end_local_date == dt.date(2026, 12, 16)
    assert moved(t, dt.date(2026, 12, 16), ZoneInfo("UTC"))
    assert not moved(t, dt.date(2026, 12, 17), ZoneInfo("Etc/GMT+12"))


def test_an_event_time_is_covered_from_the_start_through_the_end_inclusive(
    d: types.ModuleType,
) -> None:
    start, end = NOW - dt.timedelta(days=1), NOW
    t = tombstone(d, start, end, UTC)
    assert t.covers(start)
    assert t.covers(end)
    assert not t.covers(start - dt.timedelta(microseconds=1))
    assert not t.covers(end + dt.timedelta(microseconds=1))
    everything = tombstone(d, None, end, UTC)
    assert everything.covers(dt.datetime(2000, 1, 1, tzinfo=dt.UTC))


def test_every_covered_past_date_is_discarded_and_the_deletion_day_kept_while_today(
    d: types.ModuleType,
) -> None:
    tz = ZoneInfo("Europe/Berlin")  # NOW is 11:00 on 15 December there
    t = tombstone(d, dt.datetime(2026, 12, 12, 23, 30, tzinfo=dt.UTC), NOW, tz)
    discards = [t.discards_usage(dt.date(2026, 12, day), tz, NOW) for day in (12, 13, 14, 15, 16)]
    # 12 Dec: before the start date; 13 Dec: the start's local date (00:30); 15 Dec: today.
    assert discards == [False, True, True, False, False]


def test_the_deletion_day_is_discarded_once_it_has_ended(d: types.ModuleType) -> None:
    tz = ZoneInfo("Europe/Berlin")
    t = tombstone(d, None, NOW, tz)
    tomorrow = dt.datetime(2026, 12, 15, 23, 0, 1, tzinfo=dt.UTC)  # 00:00:01 on 16 Dec in Berlin
    assert not t.discards_usage(dt.date(2026, 12, 15), tz, NOW)
    assert t.discards_usage(dt.date(2026, 12, 15), tz, tomorrow)
    assert t.day_end_due(tz, tomorrow)
    assert not t.day_end_due(tz, NOW)


def test_a_cleared_deletion_day_is_discarded_even_while_today(d: types.ModuleType) -> None:
    """A CHILD tombstone is cleared at creation: all of the child's usage goes at once."""
    t = tombstone(d, None, NOW, UTC, cleared=NOW)
    assert t.discards_usage(dt.date(2026, 12, 15), UTC, NOW)
    assert not t.day_end_due(UTC, NOW + dt.timedelta(days=1))
    assert dataclasses.replace(t, end_day_cleared_at=None).day_end_due(
        UTC, NOW + dt.timedelta(days=1)
    )


def test_the_deletion_day_rule_follows_the_child_time_zone_at_the_extremes(
    d: types.ModuleType,
) -> None:
    for zone, today in (("Pacific/Kiritimati", 16), ("Etc/GMT+12", 14)):
        tz = ZoneInfo(zone)
        t = tombstone(d, None, NOW, tz)
        assert t.end_local_date == dt.date(2026, 12, today)
        assert not t.discards_usage(dt.date(2026, 12, today), tz, NOW)
        assert t.discards_usage(dt.date(2026, 12, today - 1), tz, NOW)
        assert not t.discards_usage(dt.date(2026, 12, today + 1), tz, NOW)
