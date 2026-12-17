"""The command state machine and expiry instants (tasks T157, T162; FR-059, FR-062, FR-115,
FR-117, FR-120; data-model.md §3.7; research R-72, R-73).

``transition(command, event, now)`` is the only code that changes a status:

- allowed moves follow data-model §3.7, including ``PENDING → EXECUTED | FAILED`` when the
  agent's result arrives before the delivery mark (analysis 2026-12-13);
- a move the machine does not allow is a no-op returning the command unchanged; terminal
  statuses never change; ``completed_at`` is set on every terminal move, ``closed_origin``
  exactly with ``EXPIRED`` and ``SUPERSEDED``;
- an open command whose ``expires_at`` has passed is ``EXPIRED`` (closed by ``EXPIRY``, completed
  at ``expires_at``) before any event applies; a result for it is late (not applied);
- a ``FAILED`` result needs one of the four contract codes, ``EXECUTED`` refuses one;
- LOCK and UNLOCK supersede open LOCK and UNLOCK commands; grants never supersede and are never
  superseded.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from zoneinfo import ZoneInfo

import pytest

from ogk.modules.commands.domain.command import (
    Acknowledged,
    Command,
    Delivered,
    Expired,
    InvalidResult,
    Result,
    Superseded,
    expires_at_for,
    supersedes,
    transition,
)

pytestmark = [
    pytest.mark.unit,
    pytest.mark.req("FR-059", "FR-062", "FR-115", "FR-120"),
]

T0 = dt.datetime(2026, 12, 13, 10, 0, tzinfo=dt.UTC)
NOW = T0 + dt.timedelta(minutes=1)
OPEN = ("PENDING", "DELIVERED", "ACKNOWLEDGED")
TERMINAL = ("EXECUTED", "FAILED", "EXPIRED", "SUPERSEDED")


def command(kind: str = "LOCK", status: str = "PENDING", **changes: object) -> Command:
    base = Command(
        id=uuid.uuid4(),
        parent_id=uuid.uuid4(),
        device_id=uuid.uuid4(),
        type=kind,
        grant_minutes=15 if kind == "GRANT_EXTRA_TIME" else None,
        seq=1,
        status=status,
        origin="PARENT",
        created_at=T0,
        expires_at=T0 + dt.timedelta(minutes=10),
    )
    if status in TERMINAL:
        closed = {"EXPIRED": "EXPIRY", "SUPERSEDED": "SUPERSEDED"}.get(status)
        code = "ENFORCEMENT_ERROR" if status == "FAILED" else None
        base = dataclasses.replace(base, completed_at=NOW, closed_origin=closed, failure_code=code)
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


# ----------------------------------------------------------------------------- allowed moves
@pytest.mark.parametrize(
    ("status", "event", "expected"),
    [
        ("PENDING", Delivered(), "DELIVERED"),
        ("PENDING", Acknowledged(), "ACKNOWLEDGED"),
        ("DELIVERED", Acknowledged(), "ACKNOWLEDGED"),
        ("ACKNOWLEDGED", Result("EXECUTED"), "EXECUTED"),
        ("ACKNOWLEDGED", Result("FAILED", "ENFORCEMENT_ERROR"), "FAILED"),
        ("DELIVERED", Result("EXECUTED"), "EXECUTED"),
        ("DELIVERED", Result("FAILED", "NOT_APPLICABLE"), "FAILED"),
        ("PENDING", Result("EXECUTED"), "EXECUTED"),  # the result came before the mark
        ("PENDING", Result("FAILED", "EXPIRED_ON_DEVICE"), "FAILED"),
    ],
)
def test_allowed_moves(status: str, event: object, expected: str) -> None:
    before = command(status=status)
    outcome = transition(before, event, NOW)  # type: ignore[arg-type]
    assert outcome.changed
    assert outcome.command.status == expected
    assert not outcome.late
    after = outcome.command
    if expected in TERMINAL:
        assert after.completed_at == NOW
    if expected == "DELIVERED":
        assert after.delivered_at == NOW
    if expected == "ACKNOWLEDGED":
        assert after.acknowledged_at == NOW
    assert after.closed_origin is None


def test_a_result_keeps_its_code_only_for_failed() -> None:
    failed = transition(command(status="DELIVERED"), Result("FAILED", "SUPERSEDED_ON_DEVICE"), NOW)
    assert failed.command.failure_code == "SUPERSEDED_ON_DEVICE"
    executed = transition(command(status="DELIVERED"), Result("EXECUTED"), NOW)
    assert executed.command.failure_code is None


@pytest.mark.parametrize("status", OPEN)
@pytest.mark.parametrize("origin", ["DEVICE_REVOKED", "DEVICE_REMOVED"])
def test_revoke_and_removal_expire_every_open_command(status: str, origin: str) -> None:
    outcome = transition(command("GRANT_EXTRA_TIME", status), Expired(origin), NOW)
    assert outcome.changed
    after = outcome.command
    assert (after.status, after.closed_origin, after.completed_at) == ("EXPIRED", origin, NOW)


@pytest.mark.parametrize("status", OPEN)
@pytest.mark.parametrize("kind", ["LOCK", "UNLOCK"])
def test_lock_family_commands_are_superseded(status: str, kind: str) -> None:
    newer = uuid.uuid4()
    outcome = transition(command(kind, status), Superseded(newer), NOW)
    after = outcome.command
    assert outcome.changed
    assert (after.status, after.closed_origin, after.superseded_by_id) == (
        "SUPERSEDED",
        "SUPERSEDED",
        newer,
    )
    assert after.completed_at == NOW


def test_a_grant_is_never_superseded() -> None:
    grant = command("GRANT_EXTRA_TIME")
    outcome = transition(grant, Superseded(uuid.uuid4()), NOW)
    assert (outcome.changed, outcome.command) == (False, grant)


@pytest.mark.parametrize(
    ("new", "old", "expected"),
    [
        ("LOCK", "LOCK", True),
        ("LOCK", "UNLOCK", True),
        ("UNLOCK", "LOCK", True),
        ("UNLOCK", "UNLOCK", True),
        ("LOCK", "GRANT_EXTRA_TIME", False),
        ("GRANT_EXTRA_TIME", "LOCK", False),
        ("GRANT_EXTRA_TIME", "GRANT_EXTRA_TIME", False),
    ],
)
def test_which_commands_supersede_which(new: str, old: str, expected: bool) -> None:
    assert supersedes(new, command(old)) is expected
    assert supersedes(new, command(old, "EXECUTED")) is False  # only open ones


# ----------------------------------------------------------------------------- refused moves
@pytest.mark.parametrize(
    ("status", "event"),
    [
        ("DELIVERED", Delivered()),  # a redelivery keeps the first time
        ("ACKNOWLEDGED", Delivered()),
        ("ACKNOWLEDGED", Acknowledged()),
    ],
)
def test_backward_or_repeated_moves_are_no_ops(status: str, event: object) -> None:
    before = command(status=status, delivered_at=T0, acknowledged_at=None)
    outcome = transition(before, event, NOW)  # type: ignore[arg-type]
    assert (outcome.changed, outcome.command) == (False, before)


@pytest.mark.parametrize("status", TERMINAL)
@pytest.mark.parametrize(
    "event",
    [
        Delivered(),
        Acknowledged(),
        Result("EXECUTED"),
        Result("FAILED", "ENFORCEMENT_ERROR"),
        Expired("DEVICE_REVOKED"),
        Superseded(uuid.uuid4()),
    ],
)
def test_terminal_statuses_never_change(status: str, event: object) -> None:
    before = command(status=status)
    outcome = transition(before, event, NOW)  # type: ignore[arg-type]
    assert (outcome.changed, outcome.command) == (False, before)


def test_a_result_for_an_expired_command_is_late_and_not_applied() -> None:
    expired = command(status="EXPIRED")
    outcome = transition(expired, Result("EXECUTED"), NOW)
    assert (outcome.changed, outcome.late, outcome.command) == (False, True, expired)
    superseded = command(status="SUPERSEDED")
    assert transition(superseded, Result("EXECUTED"), NOW).late is False


@pytest.mark.parametrize(
    "event",
    [
        Result("FAILED"),
        Result("FAILED", "AGENT_TEXT"),
        Result("EXECUTED", "ENFORCEMENT_ERROR"),
        Result("DONE"),
    ],
)
def test_invalid_results_are_refused(event: Result) -> None:
    with pytest.raises(InvalidResult):
        transition(command(status="DELIVERED"), event, NOW)


def test_an_unknown_closing_origin_is_refused() -> None:
    with pytest.raises(ValueError, match="origin"):
        Expired("SUPERSEDED")


# ----------------------------------------------------------------------------- lazy expiry
@pytest.mark.parametrize("status", OPEN)
@pytest.mark.parametrize("event", [Delivered(), Acknowledged(), Result("EXECUTED")])
def test_an_overdue_command_expires_before_any_event(status: str, event: object) -> None:
    late = T0 + dt.timedelta(minutes=10)  # expires_at <= now
    outcome = transition(command(status=status), event, late)  # type: ignore[arg-type]
    after = outcome.command
    assert outcome.changed  # the expiry is persisted
    assert (after.status, after.closed_origin, after.completed_at) == (
        "EXPIRED",
        "EXPIRY",
        T0 + dt.timedelta(minutes=10),
    )
    assert outcome.late is isinstance(event, Result)


def test_the_expiry_job_event_closes_with_expiry_at_the_expiry_time() -> None:
    outcome = transition(command(), Expired("EXPIRY"), T0 + dt.timedelta(minutes=12))
    assert outcome.command.completed_at == T0 + dt.timedelta(minutes=10)
    assert outcome.command.closed_origin == "EXPIRY"


def test_effective_status_on_read() -> None:
    open_command = command()
    assert open_command.effective(T0 + dt.timedelta(minutes=9)).status == "PENDING"
    seen = open_command.effective(T0 + dt.timedelta(minutes=10))
    assert (seen.status, seen.closed_origin) == ("EXPIRED", "EXPIRY")
    assert command(status="EXECUTED").effective(T0 + dt.timedelta(days=1)).status == "EXECUTED"


# ----------------------------------------------------------------------------- expiry instants
@pytest.mark.parametrize("kind", ["LOCK", "UNLOCK"])
def test_lock_and_unlock_expire_after_10_minutes(kind: str) -> None:
    assert expires_at_for(kind, T0, ZoneInfo("Europe/Berlin")) == T0 + dt.timedelta(minutes=10)


@pytest.mark.req("FR-117")
@pytest.mark.parametrize(
    ("zone", "created", "local_midnight"),
    [
        # 23:30 local in Berlin (winter, UTC+1) -> midnight of the next local date
        ("Europe/Berlin", dt.datetime(2026, 12, 13, 22, 30, tzinfo=dt.UTC), "2026-12-14T00:00"),
        # 09:00 UTC is still the previous evening in Los Angeles
        ("America/Los_Angeles", dt.datetime(2026, 12, 13, 7, 0, tzinfo=dt.UTC), "2026-12-13T00:00"),
        # the day the clocks go back in Berlin (25 hours long)
        ("Europe/Berlin", dt.datetime(2026, 10, 25, 9, 0, tzinfo=dt.UTC), "2026-10-26T00:00"),
    ],
)
@pytest.mark.req("FR-065")  # US10 reuses the grant (T428)
def test_a_grant_expires_at_the_next_local_midnight(
    zone: str, created: dt.datetime, local_midnight: str
) -> None:
    tz = ZoneInfo(zone)
    expires = expires_at_for("GRANT_EXTRA_TIME", created, tz)
    assert expires.tzinfo is not None
    assert expires.astimezone(tz).replace(tzinfo=None).isoformat(timespec="minutes") == (
        local_midnight
    )
    assert expires > created


@pytest.mark.req("FR-117")
def test_when_local_midnight_does_not_exist_the_first_existing_instant_is_used() -> None:
    tz = ZoneInfo("America/Santiago")  # 2026-09-06 00:00 jumps to 01:00
    created = dt.datetime(2026, 9, 5, 22, 0, tzinfo=tz).astimezone(dt.UTC)
    expires = expires_at_for("GRANT_EXTRA_TIME", created, tz)
    assert expires.astimezone(tz).replace(tzinfo=None) == dt.datetime(2026, 9, 6, 1, 0)
    just_before = (expires - dt.timedelta(microseconds=1)).astimezone(tz)
    assert just_before.date() == dt.date(2026, 9, 5)
