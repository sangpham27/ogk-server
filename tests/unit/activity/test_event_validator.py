"""The per-event validator (tasks T142, T149; FR-048 - FR-051, FR-055, FR-111; spec US5.3 -
US5.7; research R-24 revised, R-59 step 6; Contract Pack v1.4.1).

The first failing check decides, in this order: ``PROHIBITED_FIELD``, ``MISSING_FIELD``,
``INVALID_TYPE``, ``INVALID_SUBJECT``, ``INVALID_DURATION``, ``INVALID_TS``, ``TS_IN_FUTURE``,
``DISCARDED`` ``RETENTION_EXPIRED``, ``DEVICE_MISMATCH``, ``CHILD_MISMATCH``, ``UNKNOWN_POLICY``.
The validator never rewrites a value and never puts a value of the event into its verdict.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ogk.modules.activity.domain.events import (
    FIELDS,
    DeviceFacts,
    EventValidator,
    Outcome,
    Reason,
)

pytestmark = [
    pytest.mark.unit,
    pytest.mark.req("FR-048", "FR-049", "FR-050", "FR-051", "FR-055", "FR-111"),
]

NOW = dt.datetime(2026, 12, 12, 9, 0, tzinfo=dt.UTC)
DEVICE, CHILD, POLICY, OVERRIDE = (uuid.uuid4() for _ in range(4))
FACTS = DeviceFacts(device_id=DEVICE, child_id=CHILD, policy_ids=frozenset({POLICY, OVERRIDE}))
REGISTRABLE = {"example.org", "youtube.com", "bbc.co.uk", "xn--bcher-kva.example"}


class Names:
    """FR-101 and FR-102 as the infrastructure adapter applies them; registrable domains from
    a fixed list instead of the suffix list."""

    def is_executable(self, value: str) -> bool:
        return (
            5 <= len(value) <= 128
            and value == value.lower()
            and value.endswith(".exe")
            and not any(c in value for c in "/\\:")
            and value.isprintable()
        )

    def is_registrable_domain(self, value: str) -> bool:
        return value in REGISTRABLE


VALIDATOR = EventValidator(Names())


def raw(**changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "ts": "2026-12-12T08:59:00Z",
        "device_id": str(DEVICE),
        "child_id": str(CHILD),
        "type": "app_start",
        "subject": "minecraft.exe",
        "duration_sec": 0,
        "policy_id": str(POLICY),
    }
    body.update(changes)
    return body


def verdict(body: Any) -> tuple[Outcome, Reason | None]:
    result = VALIDATOR.check(body, FACTS, NOW)
    return result.outcome, result.reason


# ----------------------------------------------------------------------------- accepted
@pytest.mark.parametrize(
    ("kind", "subject", "duration"),
    [
        ("app_start", "minecraft.exe", 0),
        ("app_stop", "minecraft.exe", 600),
        ("app_stop", "minecraft.exe", 0),
        ("blocked_app", "game.exe", 0),
        ("domain_query", "example.org", 0),
        ("domain_query", "bbc.co.uk", 0),
        ("domain_query", "xn--bcher-kva.example", 0),
        ("blocked_domain", "youtube.com", 0),
        ("locked", "", 0),
        ("locked", "minecraft.exe", 0),
        ("quota_warning", "", 0),
        ("quota_warning", "minecraft.exe", 0),
        ("unlock_request", "", 0),
        ("override_granted", "", 0),
    ],
)
def test_each_type_accepts_its_subject(kind: str, subject: str, duration: int) -> None:
    result = VALIDATOR.check(raw(type=kind, subject=subject, duration_sec=duration), FACTS, NOW)
    assert (result.outcome, result.reason) == (Outcome.ACCEPTED, None)
    assert result.event is not None
    assert result.event.subject == subject  # never rewritten
    assert result.event.type == kind
    assert result.event.duration_sec == duration
    assert result.event.ts == dt.datetime(2026, 12, 12, 8, 59, tzinfo=dt.UTC)
    assert (result.event.device_id, result.event.child_id) == (DEVICE, CHILD)


def test_an_override_of_the_device_is_a_known_policy() -> None:
    assert verdict(raw(policy_id=str(OVERRIDE))) == (Outcome.ACCEPTED, None)


@pytest.mark.parametrize(
    "ts",
    [
        "2026-12-12T08:59:00Z",
        "2026-12-12T08:59:00.123Z",
        "2026-12-12T08:59:00.123456Z",
        "2026-12-12T08:59:00+00:00",
    ],
)
def test_rfc_3339_utc_timestamps_are_accepted(ts: str) -> None:
    assert verdict(raw(ts=ts)) == (Outcome.ACCEPTED, None)


# ----------------------------------------------------------------------------- fields
@given(
    st.text(min_size=1, max_size=30).filter(lambda k: k not in FIELDS),
    st.one_of(st.text(max_size=50), st.integers(), st.none(), st.booleans()),
)
def test_any_extra_key_is_a_prohibited_field(key: str, value: Any) -> None:
    assert verdict({**raw(), key: value}) == (Outcome.REJECTED, Reason.PROHIBITED_FIELD)


@pytest.mark.parametrize("field", FIELDS)
def test_each_missing_field_is_reported(field: str) -> None:
    body = raw()
    del body[field]
    assert verdict(body) == (Outcome.REJECTED, Reason.MISSING_FIELD)


def test_a_prohibited_field_wins_over_a_missing_one() -> None:
    body = {**raw(), "window_title": "x"}
    del body["subject"]
    assert verdict(body) == (Outcome.REJECTED, Reason.PROHIBITED_FIELD)


@pytest.mark.parametrize("body", [None, [], "event", 3])
def test_a_non_object_event_is_a_missing_field(body: Any) -> None:
    assert verdict(body) == (Outcome.REJECTED, Reason.MISSING_FIELD)


# ----------------------------------------------------------------------------- type
@pytest.mark.parametrize("kind", ["keystroke", "APP_START", "", None, 3, "screenshot"])
def test_an_unknown_type_is_invalid(kind: Any) -> None:
    assert verdict(raw(type=kind)) == (Outcome.REJECTED, Reason.INVALID_TYPE)


# ----------------------------------------------------------------------------- subject
@pytest.mark.parametrize(
    ("kind", "subject"),
    [
        ("app_start", ""),
        ("app_start", "Minecraft.exe"),
        ("app_start", "minecraft"),
        ("app_start", "C:\\Games\\minecraft.exe"),
        ("app_start", "games/minecraft.exe"),
        ("app_start", "Homework - Notepad"),  # a window title
        ("app_stop", "example.org"),
        ("blocked_app", ""),
        ("domain_query", "https://www.example.org/path?q=1"),
        ("domain_query", "www.example.org"),  # a subdomain
        ("domain_query", "example.org:443"),
        ("domain_query", "example.org."),
        ("domain_query", "192.168.1.10"),
        ("domain_query", "Example.org"),
        ("domain_query", ""),
        ("domain_query", "minecraft.exe"),
        ("blocked_domain", "co.uk"),
        ("locked", "example.org"),
        ("quota_warning", "Minecraft.exe"),
        ("unlock_request", "minecraft.exe"),
        ("override_granted", "please let me play"),
        ("app_start", "a" * 250 + ".exe"),
        ("app_start", 42),
        ("app_start", None),
    ],
)
def test_a_subject_that_does_not_fit_its_type_is_invalid(kind: str, subject: Any) -> None:
    assert verdict(raw(type=kind, subject=subject)) == (Outcome.REJECTED, Reason.INVALID_SUBJECT)


# ----------------------------------------------------------------------------- duration
@pytest.mark.parametrize(
    ("kind", "duration"),
    [
        ("app_stop", -1),
        ("app_stop", 86401),
        ("app_stop", 1.5),
        ("app_stop", "600"),
        ("app_stop", True),
        ("app_stop", None),
        ("app_start", 1),
        ("domain_query", 30),
        ("locked", 5),
    ],
)
def test_an_invalid_duration_is_refused(kind: str, duration: Any) -> None:
    subject = "example.org" if kind == "domain_query" else "minecraft.exe"
    body = raw(type=kind, subject=subject, duration_sec=duration)
    assert verdict(body) == (Outcome.REJECTED, Reason.INVALID_DURATION)


def test_the_duration_bounds_are_accepted_for_app_stop() -> None:
    assert verdict(raw(type="app_stop", duration_sec=86400)) == (Outcome.ACCEPTED, None)


# ----------------------------------------------------------------------------- time
@pytest.mark.parametrize(
    "ts",
    [
        "2026-12-12 08:59:00Z",
        "2026-12-12T08:59:00",
        "2026-12-12T09:59:00+01:00",
        "2026-12-12T08:59Z",
        "2026-13-12T08:59:00Z",
        "2026-02-30T08:59:00Z",
        "yesterday",
        "",
        1765529940,
        None,
    ],
)
def test_a_timestamp_that_is_not_rfc_3339_utc_is_invalid(ts: Any) -> None:
    assert verdict(raw(ts=ts)) == (Outcome.REJECTED, Reason.INVALID_TS)


def test_more_than_five_minutes_ahead_is_in_the_future() -> None:
    assert verdict(raw(ts="2026-12-12T09:05:00Z")) == (Outcome.ACCEPTED, None)
    assert verdict(raw(ts="2026-12-12T09:05:01Z")) == (Outcome.REJECTED, Reason.TS_IN_FUTURE)


def test_older_than_90_days_is_discarded() -> None:
    assert verdict(raw(ts="2026-09-13T09:00:00Z")) == (Outcome.ACCEPTED, None)
    assert verdict(raw(ts="2026-09-13T08:59:59Z")) == (
        Outcome.DISCARDED,
        Reason.RETENTION_EXPIRED,
    )


# ----------------------------------------------------------------------------- ownership
@pytest.mark.parametrize("device", [str(uuid.uuid4()), "not-a-uuid", 7])
def test_another_device_is_a_device_mismatch(device: Any) -> None:
    assert verdict(raw(device_id=device)) == (Outcome.REJECTED, Reason.DEVICE_MISMATCH)


@pytest.mark.parametrize("child", [str(uuid.uuid4()), "not-a-uuid"])
def test_another_child_is_a_child_mismatch(child: Any) -> None:
    assert verdict(raw(child_id=child)) == (Outcome.REJECTED, Reason.CHILD_MISMATCH)


@pytest.mark.parametrize("policy", [str(uuid.uuid4()), "not-a-uuid", None])
def test_a_policy_neither_of_the_child_nor_of_the_device_is_unknown(policy: Any) -> None:
    assert verdict(raw(policy_id=policy)) == (Outcome.REJECTED, Reason.UNKNOWN_POLICY)


def test_an_uppercase_uuid_names_the_same_device() -> None:
    assert verdict(raw(device_id=str(DEVICE).upper())) == (Outcome.ACCEPTED, None)


# ----------------------------------------------------------------------------- order
@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        (
            {"type": "keystroke", "subject": "https://x", "duration_sec": -1, "ts": "x"},
            Reason.INVALID_TYPE,
        ),
        ({"subject": "https://x", "duration_sec": -1, "ts": "x"}, Reason.INVALID_SUBJECT),
        ({"duration_sec": -1, "ts": "x"}, Reason.INVALID_DURATION),
        ({"ts": "x", "device_id": "other"}, Reason.INVALID_TS),
        ({"ts": "2026-12-12T10:00:00Z", "device_id": "other"}, Reason.TS_IN_FUTURE),
        ({"ts": "2026-01-01T00:00:00Z", "device_id": "other"}, Reason.RETENTION_EXPIRED),
        ({"device_id": "other", "child_id": "other", "policy_id": "x"}, Reason.DEVICE_MISMATCH),
        ({"child_id": "other", "policy_id": "x"}, Reason.CHILD_MISMATCH),
    ],
)
def test_the_first_failing_check_decides(changes: dict[str, Any], expected: Reason) -> None:
    assert verdict(raw(**changes))[1] == expected


# ----------------------------------------------------------------------------- no content
SENTINEL = "zq-sentinel-validator"


@pytest.mark.parametrize(
    "body",
    [
        {**raw(), SENTINEL: SENTINEL},
        raw(subject=f"https://{SENTINEL}.example.org/"),
        raw(type=SENTINEL),
        raw(ts=SENTINEL),
        raw(device_id=SENTINEL),
        raw(policy_id=SENTINEL),
    ],
)
def test_a_verdict_carries_no_value_of_the_event(body: dict[str, Any]) -> None:
    result = VALIDATOR.check(body, FACTS, NOW)
    assert result.outcome is Outcome.REJECTED
    assert result.event is None
    assert SENTINEL not in repr(dataclasses.asdict(result))
    assert SENTINEL not in repr(result)
