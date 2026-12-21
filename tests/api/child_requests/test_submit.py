"""``POST /child-view/requests`` (task T202; FR-063, FR-064, FR-133, FR-134; Contract Pack v1.8.0
``childViewCreateRequest``; research R-99; analysis H2, H3, H4).

- the child view's token decides the child and the device; the body is ``type`` and, for a
  website report only, ``domain`` (no other field, no free text);
- a reported host is stored and returned as its registrable domain; a URL, an IP literal or a
  bare public suffix is 422 ``domain`` ``INVALID_HOSTNAME``;
- at most 3 **live** pending requests of one type per device (a request is live while
  ``created_at > now - 30 d``); the fourth is 409 ``TOO_MANY_PENDING_REQUESTS``;
- ``Idempotency-Key``: a replay is 200 with ``Idempotent-Replayed: true`` (even at the cap); a
  submission that loses the race for the key is answered as the replay (one row); the key with
  another body is 422 ``IDEMPOTENCY_KEY_REUSED``;
- a submission writes no household audit record (R-99);
- a parent session or a device token is 401 (the child view's 201 is the positive control).
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.acceptance.test_q05_q07_policies import Agent, enroll_agent, fingerprint
from tests.acceptance.test_q15_requests import child_view, submit
from tests.api.child_requests.conftest import insert_request
from tests.api.conftest import Contract
from tests.api.devices.conftest import Household

pytestmark = [pytest.mark.api, pytest.mark.req("FR-063", "FR-064", "FR-133", "FR-134")]

DAY_30 = dt.timedelta(days=30)
SECOND = dt.timedelta(seconds=1)
KEY = "0e9b1c2d-3f4a-4b5c-8d6e-7f8091a2b3c4"


def agent_and_view(client: TestClient, household: Household) -> tuple[Agent, dict[str, str]]:
    agent = enroll_agent(client, household, fingerprint())
    return agent, child_view(client, agent)


def rows(db: sqlite3.Connection, device_id: str) -> int:
    query = "SELECT count(*) FROM child_requests WHERE device_id = ?"
    return int(db.execute(query, (device_id,)).fetchone()[0])


def household_records(db: sqlite3.Connection) -> int:
    return int(db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0])


def detail(response: Any) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = response.json()["error"]["details"]
    return details


# ----------------------------------------------------------------------------- created
def test_a_child_asks_for_more_time_from_its_device(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract],
    fake_clock: FakeClock,
) -> None:  # fmt: skip
    agent, child = agent_and_view(bclient, home)
    before = household_records(db)
    body = contract.assert_matches(submit(bclient, child, "ADDITIONAL_TIME"), "ChildRequest", 201)
    assert (body["child_id"], body["device_id"]) == (home.child_id, agent.device_id)
    assert (body["type"], body["domain"], body["status"]) == ("ADDITIONAL_TIME", None, "PENDING")
    assert (body["decided_at"], body["decision_note"], body["grant_command"]) == (None, None, None)
    assert dt.datetime.fromisoformat(body["created_at"]) == fake_clock.now()
    assert rows(db, agent.device_id) == 1
    assert household_records(db) == before  # a submission is not audited (R-99)


@pytest.mark.parametrize(
    ("host", "stored"),
    [("m.youtube.com", "youtube.com"), ("youtube.com", "youtube.com"),
     ("a.b.example.co.uk", "example.co.uk")],
)  # fmt: skip
def test_a_reported_host_is_stored_as_its_registrable_domain(
    bclient: TestClient, home: Household, contract: type[Contract], host: str, stored: str
) -> None:
    _, child = agent_and_view(bclient, home)
    response = submit(bclient, child, "BLOCKED_SITE", host)
    body = contract.assert_matches(response, "ChildRequest", 201)
    assert (body["type"], body["domain"]) == ("BLOCKED_SITE", stored)


# ----------------------------------------------------------------------------- refused bodies
@pytest.mark.parametrize(
    "host", ["https://youtube.com/watch", "192.0.2.10", "co.uk", "com", "YouTube.com", "a b.com"]
)
def test_a_host_that_names_no_site_is_refused(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract],
    host: str,
) -> None:  # fmt: skip
    agent, child = agent_and_view(bclient, home)
    response = submit(bclient, child, "BLOCKED_SITE", host)
    contract.assert_error(response, 422, "VALIDATION_FAILED")
    assert detail(response) == [{"field": "domain", "issue": "INVALID_HOSTNAME"}]
    assert rows(db, agent.device_id) == 0


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"type": "ADDITIONAL_TIME", "domain": "youtube.com"}, "domain"),
        ({"type": "BLOCKED_SITE"}, "domain"),
        ({"type": "ADDITIONAL_TIME", "message": "please"}, "message"),
        ({"type": "LOCK"}, "type"),
        ({}, "type"),
    ],
)
def test_a_body_outside_the_contract_is_refused(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract],
    *, body: dict[str, Any], field: str,
) -> None:  # fmt: skip
    agent, child = agent_and_view(bclient, home)
    response = bclient.post(f"{API}/child-view/requests", json=body, headers=child)
    contract.assert_error(response, 422, "VALIDATION_FAILED")
    assert field in {d["field"].rsplit(".", 1)[-1] for d in detail(response)}
    assert rows(db, agent.device_id) == 0


# ----------------------------------------------------------------------------- the cap
def test_the_fourth_live_pending_request_of_a_type_on_a_device_is_refused(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract]
) -> None:
    agent, child = agent_and_view(bclient, home)
    for _ in range(3):
        assert submit(bclient, child, "ADDITIONAL_TIME").status_code == 201
    contract.assert_error(
        submit(bclient, child, "ADDITIONAL_TIME"), 409, "TOO_MANY_PENDING_REQUESTS"
    )
    assert rows(db, agent.device_id) == 3
    # another type on the same device, and the same type on another device, are still accepted
    assert submit(bclient, child, "BLOCKED_SITE", "youtube.com").status_code == 201
    _, other = agent_and_view(bclient, home)
    assert submit(bclient, other, "ADDITIONAL_TIME").status_code == 201


@pytest.mark.parametrize(("age", "counted"), [(DAY_30 - SECOND, True), (DAY_30, False),
                                               (DAY_30 + SECOND, False)])  # fmt: skip
def test_the_cap_counts_live_requests_only(
    bclient: TestClient, home: Household, db: sqlite3.Connection, fake_clock: FakeClock,
    age: dt.timedelta, *, counted: bool,
) -> None:  # fmt: skip
    agent, child = agent_and_view(bclient, home)
    old = fake_clock.now() - age
    for _ in range(3):
        insert_request(db, child_id=home.child_id, device_id=agent.device_id, created_at=old)
    response = submit(bclient, child, "ADDITIONAL_TIME")
    assert response.status_code == (409 if counted else 201), response.text


def test_decided_requests_do_not_count(
    bclient: TestClient, home: Household, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    agent, child = agent_and_view(bclient, home)
    for status in ("APPROVED", "REJECTED", "EXPIRED"):
        insert_request(db, child_id=home.child_id, device_id=agent.device_id,
                       created_at=fake_clock.now() - SECOND, status=status)  # fmt: skip
    assert submit(bclient, child, "ADDITIONAL_TIME").status_code == 201


# ----------------------------------------------------------------------------- the key
def test_a_replay_answers_with_the_same_request_even_at_the_cap(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract]
) -> None:
    agent, child = agent_and_view(bclient, home)
    first = submit(bclient, child, "ADDITIONAL_TIME", key=KEY)
    assert first.status_code == 201
    assert "Idempotent-Replayed" not in first.headers
    for _ in range(2):
        assert submit(bclient, child, "ADDITIONAL_TIME").status_code == 201
    again = submit(bclient, child, "ADDITIONAL_TIME", key=KEY)
    body = contract.assert_matches(again, "ChildRequest", 200)
    assert again.headers["Idempotent-Replayed"] == "true"
    assert body == first.json()
    assert rows(db, agent.device_id) == 3


def test_the_key_with_another_body_is_refused(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract]
) -> None:
    agent, child = agent_and_view(bclient, home)
    assert submit(bclient, child, "ADDITIONAL_TIME", key=KEY).status_code == 201
    contract.assert_error(
        submit(bclient, child, "BLOCKED_SITE", "youtube.com", key=KEY), 422,
        "IDEMPOTENCY_KEY_REUSED",
    )  # fmt: skip
    assert rows(db, agent.device_id) == 1


@pytest.mark.req("FR-063")
def test_the_key_with_a_different_executable_is_refused(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract]
) -> None:
    """The request hash covers ``executable`` (it is in ``model_dump(exclude_none=True)``), so the
    same key with a different application is a reuse, not a replay (Contract Pack v1.10.0)."""
    agent, child = agent_and_view(bclient, home)

    def report(name: str) -> Any:
        return bclient.post(
            f"{API}/child-view/requests", json={"type": APP, "executable": name},
            headers={**child, "Idempotency-Key": KEY},
        )  # fmt: skip

    assert report("scratch.exe").status_code == 201
    contract.assert_error(report("minecraft.exe"), 422, "IDEMPOTENCY_KEY_REUSED")
    assert rows(db, agent.device_id) == 1


def test_a_submission_that_loses_the_race_for_its_key_is_answered_as_the_replay(
    bclient: TestClient, business_app: Any, home: Household, db: sqlite3.Connection,
    contract: type[Contract],
) -> None:  # fmt: skip
    """Two submissions with one key and body: the second one's look-up ran before the first
    committed, so its insert meets the unique key; it answers as the replay (analysis H4)."""
    agent, child = agent_and_view(bclient, home)
    first = submit(bclient, child, "ADDITIONAL_TIME", key=KEY)
    assert first.status_code == 201
    ctx = business_app.state.container.business.child_requests.ctx
    real = ctx.requests
    missed: list[bool] = []

    class LateLookup:
        """The repository, except that the first key look-up misses (it ran before the commit)."""

        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

        def by_idempotency_key(self, *args: Any) -> Any:
            if not missed:
                missed.append(True)
                return None
            return self._inner.by_idempotency_key(*args)

    ctx.requests = lambda uow: LateLookup(real(uow))
    try:
        second = submit(bclient, child, "ADDITIONAL_TIME", key=KEY)
    finally:
        ctx.requests = real
    assert missed == [True]
    body = contract.assert_matches(second, "ChildRequest", 200)
    assert second.headers["Idempotent-Replayed"] == "true"
    assert body == first.json()
    assert rows(db, agent.device_id) == 1


# ----------------------------------------------------------------------------- who may submit
def test_only_a_child_view_token_may_submit(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract]
) -> None:
    agent, child = agent_and_view(bclient, home)
    body = {"type": "ADDITIONAL_TIME"}
    url = f"{API}/child-view/requests"
    contract.assert_error(
        bclient.post(url, json=body, headers=home.session.headers()), 401, "UNAUTHENTICATED"
    )
    contract.assert_error(
        bclient.post(url, json=body, headers=agent.headers()), 401, "UNAUTHENTICATED"
    )
    contract.assert_error(bclient.post(url, json=body), 401, "UNAUTHENTICATED")
    assert rows(db, agent.device_id) == 0
    assert bclient.post(url, json=body, headers=child).status_code == 201  # positive control


# ----------------------------------------------------------------------------- blocked application
@pytest.mark.req("FR-063")
def test_a_child_reports_a_blocked_application(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract]
) -> None:
    """Contract Pack v1.10.0: ``BLOCKED_APP`` with ``executable`` (assignment NT3)."""
    agent, child = agent_and_view(bclient, home)
    response = bclient.post(
        f"{API}/child-view/requests",
        json={"type": "BLOCKED_APP", "executable": "scratch.exe"},
        headers=child,
    )
    body = contract.assert_matches(response, "ChildRequest", 201)
    assert (body["type"], body["executable"], body["domain"]) == (
        "BLOCKED_APP",
        "scratch.exe",
        None,
    )
    assert rows(db, agent.device_id) == 1


APP = "BLOCKED_APP"


@pytest.mark.parametrize(
    ("body", "field", "issue"),
    [
        ({"type": APP}, "executable", "REQUIRED"),
        ({"type": APP, "executable": "Scratch.exe"}, "executable", "INVALID_EXE_NAME"),
        ({"type": APP, "executable": "C:\\Games\\x.exe"}, "executable", "INVALID_EXE_NAME"),
        ({"type": APP, "executable": "scratch"}, "executable", "INVALID_EXE_NAME"),
        ({"type": APP, "executable": "a.exe", "domain": "youtube.com"}, "domain", "NOT_ALLOWED"),
        ({"type": "ADDITIONAL_TIME", "executable": "a.exe"}, "executable", "NOT_ALLOWED"),
        (
            {"type": "BLOCKED_SITE", "domain": "youtube.com", "executable": "a.exe"},
            "executable",
            "NOT_ALLOWED",
        ),
    ],
)  # fmt: skip
def test_an_application_report_outside_the_contract_is_refused(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: type[Contract],
    *, body: dict[str, Any], field: str, issue: str,
) -> None:  # fmt: skip
    agent, child = agent_and_view(bclient, home)
    response = bclient.post(f"{API}/child-view/requests", json=body, headers=child)
    contract.assert_error(response, 422, "VALIDATION_FAILED")
    assert {"field": field, "issue": issue} in detail(response)
    assert rows(db, agent.device_id) == 0


def test_application_reports_have_their_own_cap(
    bclient: TestClient, home: Household, contract: type[Contract]
) -> None:
    _, child = agent_and_view(bclient, home)

    def report(name: str) -> Any:
        return bclient.post(
            f"{API}/child-view/requests", json={"type": "BLOCKED_APP", "executable": name},
            headers=child,
        )  # fmt: skip

    for name in ("a.exe", "b.exe", "c.exe"):
        assert report(name).status_code == 201
    contract.assert_error(report("d.exe"), 409, "TOO_MANY_PENDING_REQUESTS")
    assert submit(bclient, child, "BLOCKED_SITE", "youtube.com").status_code == 201
