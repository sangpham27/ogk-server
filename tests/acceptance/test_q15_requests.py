"""Quickstart Q15 as user journeys (task T201; US10.1 - US10.13; Contract Pack v1.8.0,
``childViewCreateRequest``, ``childViewListRequests``, ``listChildRequests``,
``getChildRequest``, ``approveChildRequest``, ``rejectChildRequest``).

A child asks for more time or reports a blocked website from the child view; the parent sees the
child's requests and approves or rejects them; an approved extra-time request grants 15 minutes to
the originating device once; requests expire after 30 days, are deleted 90 days after they end or
at once with the child. Each journey is red until the **last** GREEN task it needs (tasks.md,
Phase 12, group (a)):

- submitting, the cap and the key (US10.1 - US10.3) → T207;
- the parent's list and get, the child's list (US10.9, US10.10) → T208;
- boundaries of the routes (US10.11) → T208;
- approve, reject, the grant and the inactive device (US10.4 - US10.8) → T437;
- expiry (US10.12) → T211;
- retention and deletion with the child, kept by an activity deletion (US10.13) → T440.

Unmarked journeys already hold and stay as regressions: a child-view token is 401 on a parent
route, and a revoked device's child-view token is 401. Contract details are in
tests/api/child_requests/ (T202, T434, T203).
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API, PASSWORD, sign_in
from tests.acceptance.test_q05_q07_policies import (
    Agent,
    content,
    enroll_agent,
    error_code,
    fingerprint,
    heartbeat,
)
from tests.acceptance.test_q13_q19_privacy import accepted, delete_child, refresh, run
from tests.api.devices.conftest import Household, audit_entries, revoke

pytestmark = pytest.mark.req(
    "FR-008",
    "FR-011",
    "FR-063",
    "FR-064",
    "FR-064a",
    "FR-065",
    "FR-066",
    "FR-067",
    "FR-133",
    "FR-134",
    "FR-135",
    "FR-136",
    "FR-137",
    "SC-037",
    "SC-038",
    "SC-039",
)

PARENT = "parent@example.test"  # the ``home`` fixture's parent (tests/api/devices/conftest.py)


# ----------------------------------------------------------------------------- helpers
def child_view(client: TestClient, agent: Agent) -> dict[str, str]:
    """A child-view bearer issued through the agent's device (15 minutes, US2)."""
    response = client.post(f"{API}/device/child-view-tokens", headers=agent.headers())
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def submit(
    client: TestClient, child: dict[str, str], kind: str, domain: str | None = None,
    key: str | None = None,
) -> Any:  # fmt: skip
    body: dict[str, Any] = {"type": kind}
    if domain is not None:
        body["domain"] = domain
    headers = {**child, **({"Idempotency-Key": key} if key else {})}
    return client.post(f"{API}/child-view/requests", json=body, headers=headers)


def submitted(client: TestClient, child: dict[str, str], kind: str, **kwargs: Any) -> Any:
    response = submit(client, child, kind, **kwargs)
    assert response.status_code == 201, response.text
    return response.json()


def decide(
    client: TestClient, household: Household, request_id: str, decision: str,
    note: str | None = None,
) -> Any:  # fmt: skip
    return client.post(
        f"{API}/child-requests/{request_id}/{decision}",
        json={} if note is None else {"note": note},
        headers=household.session.headers(),
    )


def get_request(client: TestClient, household: Household, request_id: str) -> Any:
    return client.get(f"{API}/child-requests/{request_id}", headers=household.session.headers())


def parent_list(client: TestClient, household: Household, **params: Any) -> Any:
    return client.get(
        f"{API}/children/{household.child_id}/requests",
        params=params,
        headers=household.session.headers(),
    )


def child_list(client: TestClient, child: dict[str, str]) -> Any:
    return client.get(f"{API}/child-view/requests", headers=child)


def requests_of(db: sqlite3.Connection, child_id: str) -> int:
    query = "SELECT count(*) FROM child_requests WHERE child_id = ?"
    return int(db.execute(query, (child_id,)).fetchone()[0])


def at(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value)


def agent_with_view(client: TestClient, household: Household) -> tuple[Agent, dict[str, str]]:
    agent = enroll_agent(client, household, fingerprint())
    return agent, child_view(client, agent)


# ----------------------------------------------------------------------------- A. submitting
@pytest.mark.red(story="US10", task="T207")
def test_us10_1_3_the_child_asks_and_the_cap_and_the_key_hold(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    agent, child = agent_with_view(bclient, home)
    first = submitted(bclient, child, "ADDITIONAL_TIME", key="5b3f1d2e-0c4a-4d6e-8f1a-2b3c4d5e6f70")
    assert (first["status"], first["type"], first["domain"]) == ("PENDING", "ADDITIONAL_TIME", None)
    assert (first["child_id"], first["device_id"]) == (home.child_id, agent.device_id)

    # US10.2: only the registrable domain is kept; an IP literal is refused and nothing stored.
    site = submitted(bclient, child, "BLOCKED_SITE", domain="m.youtube.com")
    assert site["domain"] == "youtube.com"
    refused = submit(bclient, child, "BLOCKED_SITE", domain="192.168.1.10")
    assert (refused.status_code, error_code(refused)) == (422, "VALIDATION_FAILED")
    assert requests_of(db, home.child_id) == 2

    # US10.3: the same key and body is the same request; another body with it is refused.
    again = submit(bclient, child, "ADDITIONAL_TIME", key="5b3f1d2e-0c4a-4d6e-8f1a-2b3c4d5e6f70")
    assert (again.status_code, again.json()["id"]) == (200, first["id"])
    reused = submit(
        bclient, child, "BLOCKED_SITE", domain="example.com",
        key="5b3f1d2e-0c4a-4d6e-8f1a-2b3c4d5e6f70",
    )  # fmt: skip
    assert (reused.status_code, error_code(reused)) == (422, "IDEMPOTENCY_KEY_REUSED")

    # At most 3 pending of one type per device; the other type is still accepted.
    submitted(bclient, child, "ADDITIONAL_TIME")
    submitted(bclient, child, "ADDITIONAL_TIME")
    fourth = submit(bclient, child, "ADDITIONAL_TIME")
    assert (fourth.status_code, error_code(fourth)) == (409, "TOO_MANY_PENDING_REQUESTS")
    submitted(bclient, child, "BLOCKED_SITE", domain="example.org")
    assert requests_of(db, home.child_id) == 5


# ----------------------------------------------------------------------------- C. visibility
@pytest.mark.red(story="US10", task="T208")
def test_us10_9_10_the_parent_and_the_child_see_the_requests(
    bclient: TestClient, home: Household
) -> None:
    _, child = agent_with_view(bclient, home)
    older = submitted(bclient, child, "ADDITIONAL_TIME")
    newer = submitted(bclient, child, "BLOCKED_SITE", domain="example.com")

    page = parent_list(bclient, home)
    assert page.status_code == 200, page.text
    assert [r["id"] for r in page.json()["items"]] == [newer["id"], older["id"]]  # newest first
    pending = parent_list(bclient, home, status="PENDING", limit=1)
    assert [r["id"] for r in pending.json()["items"]] == [newer["id"]]
    rest = parent_list(bclient, home, status="PENDING", cursor=pending.json()["next_cursor"])
    assert [r["id"] for r in rest.json()["items"]] == [older["id"]]
    assert get_request(bclient, home, older["id"]).json()["status"] == "PENDING"

    mine = child_list(bclient, child)
    assert mine.status_code == 200, mine.text
    assert [r["id"] for r in mine.json()["items"]] == [newer["id"], older["id"]]


@pytest.mark.red(story="US10", task="T208")
def test_us10_11_other_households_admins_and_the_child_view_are_refused(
    bclient: TestClient, home: Household, neighbour: Household, admin: Any
) -> None:
    _, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    # Positive control on the same routes: the owner reads the request and the list.
    assert get_request(bclient, home, request["id"]).status_code == 200
    assert parent_list(bclient, home).status_code == 200

    assert get_request(bclient, neighbour, request["id"]).status_code == 404
    other = bclient.get(
        f"{API}/children/{home.child_id}/requests", headers=neighbour.session.headers()
    )
    assert other.status_code == 404
    as_admin = bclient.get(f"{API}/child-requests/{request['id']}", headers=admin.headers())
    assert as_admin.status_code == 403
    # The child view reads its own list only; every parent request route is 401 for it.
    assert bclient.get(f"{API}/child-requests/{request['id']}", headers=child).status_code == 401
    approve = bclient.post(f"{API}/child-requests/{request['id']}/approve", json={}, headers=child)
    assert approve.status_code == 401


# ----------------------------------------------------------------------------- B. deciding
@pytest.mark.red(story="US10", task="T437")
def test_us10_4_5_7_an_approval_grants_15_minutes_once_and_the_child_sees_it(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")

    approved = decide(bclient, home, request["id"], "approve", note="Finish your homework first")
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert (body["status"], body["decision_note"]) == ("APPROVED", "Finish your homework first")
    grant = body["grant_command"]
    assert grant is not None
    assert grant["status"] == "PENDING"

    # Exactly one grant, to the originating device, delivered like any US6 command.
    delivered = heartbeat(bclient, agent, fake_clock).json()["commands"]
    assert [c["command_id"] for c in delivered] == [grant["command_id"]]
    query = "SELECT origin, child_request_id FROM remote_commands WHERE device_id = ?"
    assert db.execute(query, (agent.device_id,)).fetchall() == [("CHILD_REQUEST", request["id"])]
    assert len(audit_entries(db, "CHILD_REQUEST_APPROVED")) == 1

    # US10.7: a second decision is refused and the outcome stands.
    twice = decide(bclient, home, request["id"], "approve")
    assert (twice.status_code, error_code(twice)) == (409, "REQUEST_ALREADY_RESOLVED")
    late = decide(bclient, home, request["id"], "reject")
    assert (late.status_code, error_code(late)) == (409, "REQUEST_ALREADY_RESOLVED")

    # The child sees the outcome, the note and the grant's status (US10.4, US10.10).
    (seen,) = child_list(bclient, child).json()["items"]
    assert (seen["status"], seen["decision_note"]) == ("APPROVED", "Finish your homework first")
    assert seen["grant_command"]["command_id"] == grant["command_id"]


@pytest.mark.red(story="US10", task="T437")
def test_us10_4_6_a_rejection_and_a_site_approval_change_no_policy(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    _, child = agent_with_view(bclient, home)
    site = submitted(bclient, child, "BLOCKED_SITE", domain="example.com")
    time = submitted(bclient, child, "ADDITIONAL_TIME")
    versions = db.execute("SELECT count(*) FROM policy_versions").fetchone()[0]

    approved = decide(bclient, home, site["id"], "approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["grant_command"] is None
    rejected = decide(bclient, home, time["id"], "reject", note="Not today")
    assert rejected.status_code == 200, rejected.text
    assert (rejected.json()["status"], rejected.json()["grant_command"]) == ("REJECTED", None)

    assert db.execute("SELECT count(*) FROM policy_versions").fetchone()[0] == versions
    assert db.execute("SELECT count(*) FROM remote_commands").fetchone()[0] == 0
    assert len(audit_entries(db, "CHILD_REQUEST_REJECTED")) == 1


@pytest.mark.red(story="US10", task="T437")
def test_us10_8_an_inactive_device_gets_no_time_and_the_request_stays_pending(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    assert revoke(bclient, home, agent.device_id).status_code == 200

    refused = decide(bclient, home, request["id"], "approve")
    assert (refused.status_code, error_code(refused)) == (409, "TARGET_DEVICE_INACTIVE")
    assert get_request(bclient, home, request["id"]).json()["status"] == "PENDING"
    assert db.execute("SELECT count(*) FROM remote_commands").fetchone()[0] == 0
    assert audit_entries(db, "CHILD_REQUEST_APPROVED") == []

    rejected = decide(bclient, home, request["id"], "reject")  # the parent can still reject it
    assert (rejected.status_code, rejected.json()["status"]) == (200, "REJECTED")


# ----------------------------------------------------------------------------- D. expiry, deletion
@pytest.mark.red(story="US10", task="T211")
def test_us10_12_a_request_pending_for_30_days_expires(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    agent, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")

    fake_clock.advance(days=30)
    run(business_app, "expire_child_requests")
    home = Household(sign_in(business_app, PARENT, PASSWORD), home.child_id)
    stored = get_request(bclient, home, request["id"]).json()
    assert stored["status"] == "EXPIRED"
    assert at(stored["decided_at"]) == at(request["created_at"]) + dt.timedelta(days=30)
    refused = decide(bclient, home, request["id"], "approve")
    assert (refused.status_code, error_code(refused)) == (409, "REQUEST_EXPIRED")

    refresh(bclient, agent)
    (seen,) = child_list(bclient, child_view(bclient, agent)).json()["items"]
    assert seen["status"] == "EXPIRED"


@pytest.mark.red(story="US10", task="T440")
def test_us10_13_requests_follow_retention_stay_with_activity_and_go_with_the_child(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    _, child = agent_with_view(bclient, home)
    rejected = submitted(bclient, child, "ADDITIONAL_TIME")
    kept = submitted(bclient, child, "BLOCKED_SITE", domain="example.com")
    assert decide(bclient, home, rejected["id"], "reject").status_code == 200

    # An activity-data deletion keeps the requests (R-26).
    accepted(bclient, home)
    run(business_app, "privacy_deletions")
    assert requests_of(db, home.child_id) == 2

    # 91 days later the rejected request is gone; the other expired at day 30 and stays.
    fake_clock.advance(days=91)
    run(business_app, "expire_child_requests")
    run(business_app, "retention_operational")
    query = "SELECT id FROM child_requests WHERE child_id = ?"
    assert [r[0] for r in db.execute(query, (home.child_id,)).fetchall()] == [kept["id"]]

    # A child deletion: the request disappears at once and is deleted by the deletion job.
    home = Household(sign_in(business_app, PARENT, PASSWORD), home.child_id)
    assert get_request(bclient, home, kept["id"]).status_code == 200  # positive control
    assert delete_child(bclient, home).status_code == 202
    assert get_request(bclient, home, kept["id"]).status_code == 404
    run(business_app, "privacy_deletions")
    assert requests_of(db, home.child_id) == 0


# ----------------------------------------------------------------------------- regressions
def test_a_child_view_token_is_refused_on_a_parent_route(
    bclient: TestClient, home: Household
) -> None:
    _, child = agent_with_view(bclient, home)
    refused = bclient.post(
        f"{API}/children/{home.child_id}/policy/versions",
        json={"expected_version": 1, "content": content()},
        headers=child,
    )
    assert refused.status_code == 401


def test_a_revoked_devices_child_view_token_is_refused(
    bclient: TestClient, home: Household
) -> None:
    agent, child = agent_with_view(bclient, home)
    assert bclient.get(f"{API}/child-view/policy", headers=child).status_code == 200
    assert revoke(bclient, home, agent.device_id).status_code == 200
    assert bclient.get(f"{API}/child-view/policy", headers=child).status_code == 401
