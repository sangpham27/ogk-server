"""The child-request domain and the note rule (task T206; FR-063, FR-064, FR-064a, FR-065,
FR-133, FR-134; data-model.md §3.8; research R-99 - R-101).

- the types ``ADDITIONAL_TIME`` and ``BLOCKED_SITE``: a domain exactly for a website report
  (data-model.md ``child_requests.type``, ``child_requests.domain``);
- the statuses ``PENDING``, ``APPROVED``, ``REJECTED``, ``EXPIRED``; a parent decides only a live
  pending request, once (data-model.md ``child_requests.status``, ``child_requests.decided_at``);
- **one expiry rule** (analysis H2): a request is live while ``created_at > now - 30 d``; at
  exactly 30 days it is expired, and reads show it ``EXPIRED`` with ``decided_at = created_at +
  30 d`` before the job has run;
- the note (data-model.md ``child_requests.decision_note``) follows the policy rule-reason rules:
  1 - 200 characters after NFC, Basic Multilingual Plane only, stored NFC;
- at most 3 live pending requests of one type per device.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import types
import uuid

import pytest

from ogk.shared.domain.errors import Conflict, InvalidValue

pytestmark = [
    pytest.mark.unit,
    pytest.mark.req("FR-063", "FR-064", "FR-064a", "FR-065", "FR-133", "FR-134"),
]

NOW = dt.datetime(2026, 12, 17, 10, 0, tzinfo=dt.UTC)
DAY_30 = dt.timedelta(days=30)
SECOND = dt.timedelta(seconds=1)
PARENT = uuid.UUID("22222222-2222-4222-8222-222222222222")


@pytest.fixture
def r() -> types.ModuleType:
    from ogk.modules.child_requests.domain import request  # noqa: PLC0415 - absent until T432

    return request


@pytest.fixture
def rules() -> types.ModuleType:
    from ogk.modules.child_requests.application import rules  # noqa: PLC0415 - absent until T432

    return rules


def new(r: types.ModuleType, kind: str = "ADDITIONAL_TIME", domain: str | None = None) -> object:
    return r.ChildRequest.new(
        id=uuid.uuid4(),
        parent_id=PARENT,
        child_id=uuid.uuid4(),
        device_id=uuid.uuid4(),
        type=kind,
        domain=domain,
        now=NOW,
    )


# ----------------------------------------------------------------------------- vocabulary
def test_the_types_and_statuses_are_the_contracts(r: types.ModuleType) -> None:
    assert [t.value for t in r.RequestType] == ["ADDITIONAL_TIME", "BLOCKED_SITE", "BLOCKED_APP"]
    assert [s.value for s in r.RequestStatus] == ["PENDING", "APPROVED", "REJECTED", "EXPIRED"]
    assert (r.PENDING_CAP, r.EXPIRY) == (3, DAY_30)


def test_a_new_request_is_pending_and_a_domain_belongs_only_to_a_website_report(
    r: types.ModuleType,
) -> None:
    time = new(r)
    assert (time.status, time.domain, time.created_at, time.decided_at) == (
        "PENDING", None, NOW, None,
    )  # fmt: skip
    site = new(r, "BLOCKED_SITE", "youtube.com")
    assert site.domain == "youtube.com"
    with pytest.raises(InvalidValue) as missing:
        new(r, "BLOCKED_SITE")
    assert missing.value.details == [{"field": "domain", "issue": "REQUIRED"}]
    with pytest.raises(InvalidValue) as extra:
        new(r, "ADDITIONAL_TIME", "youtube.com")
    assert extra.value.details == [{"field": "domain", "issue": "NOT_ALLOWED"}]


# ----------------------------------------------------------------------------- expiry rule
@pytest.mark.parametrize(
    ("age", "live"),
    [(DAY_30 - SECOND, True), (DAY_30, False), (DAY_30 + SECOND, False)],
)
def test_one_expiry_rule_live_while_younger_than_30_days(
    r: types.ModuleType, age: dt.timedelta, *, live: bool
) -> None:
    request = new(r)
    now = NOW + age
    assert request.is_live(now) is live
    assert (request.created_at > r.live_after(now)) is live  # the same rule as the SQL
    shown = request.effective(now)
    if live:
        assert (shown.status, shown.decided_at) == ("PENDING", None)
    else:
        assert (shown.status, shown.decided_at) == ("EXPIRED", NOW + DAY_30)


def test_a_decided_request_is_shown_as_it_is(r: types.ModuleType) -> None:
    decided = new(r).decide("REJECTED", PARENT, None, NOW + SECOND)
    later = NOW + 2 * DAY_30
    assert decided.effective(later) == decided


# ----------------------------------------------------------------------------- decisions
@pytest.mark.parametrize("decision", ["APPROVED", "REJECTED"])
def test_a_parent_decides_a_live_request_once(r: types.ModuleType, decision: str) -> None:
    request = new(r)
    at = NOW + DAY_30 - SECOND
    done = request.decide(decision, PARENT, "Not today", at)
    assert (done.status, done.decided_at, done.decided_by_user_id, done.decision_note) == (
        decision, at, PARENT, "Not today",
    )  # fmt: skip
    assert dataclasses.replace(done, status="PENDING", decided_at=None,
                               decided_by_user_id=None, decision_note=None) == request  # fmt: skip
    for again in ("APPROVED", "REJECTED"):
        with pytest.raises(Conflict) as refused:
            done.decide(again, PARENT, None, at)
        assert refused.value.code == "REQUEST_ALREADY_RESOLVED"


@pytest.mark.parametrize("age", [DAY_30, DAY_30 + SECOND])
def test_an_overdue_or_expired_request_cannot_be_decided(
    r: types.ModuleType, age: dt.timedelta
) -> None:
    request = new(r)
    with pytest.raises(Conflict) as overdue:
        request.decide("APPROVED", PARENT, None, NOW + age)
    assert overdue.value.code == "REQUEST_EXPIRED"
    expired = request.effective(NOW + age)
    with pytest.raises(Conflict) as stored:
        expired.decide("REJECTED", PARENT, None, NOW + age)
    assert stored.value.code == "REQUEST_EXPIRED"


def test_only_a_parents_decision_is_accepted(r: types.ModuleType) -> None:
    with pytest.raises(ValueError, match="EXPIRED"):
        new(r).decide("EXPIRED", PARENT, None, NOW)


# ----------------------------------------------------------------------------- the note
@pytest.mark.parametrize(
    ("note", "stored"),
    [
        (None, None),
        ("ok", "ok"),
        ("x" * 200, "x" * 200),
        ("Café", "Café"),  # stored NFC
    ],
)
def test_a_note_is_optional_and_stored_nfc(
    rules: types.ModuleType, note: str | None, stored: str | None
) -> None:
    assert rules.decision_note(note) == stored


@pytest.mark.parametrize(
    ("note", "issue"),
    [
        ("", "LENGTH_1_TO_200"),
        ("x" * 201, "LENGTH_1_TO_200"),
        ("\U0001f600", "UNSUPPORTED_CHARACTER"),
    ],
)
def test_a_note_outside_the_rule_reason_rules_is_refused(
    rules: types.ModuleType, note: str, issue: str
) -> None:
    with pytest.raises(InvalidValue) as refused:
        rules.decision_note(note)
    assert refused.value.details == [{"field": "note", "issue": issue}]
