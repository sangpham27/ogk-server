"""Quickstart Q12 as user journeys (task T171; US7.1 - US7.10; Contract Pack v1.6.0,
``listPolicyHistory`` and ``childViewPolicyHistory``).

The parent and the child read the same policy history of the child, the source address of each
parent change included (``SYSTEM`` records have none); a parent's revoke and removal are
security events; security events are deleted after one year; no job deletes a policy audit
record. Each journey is red until the **last** GREEN task it needs (tasks.md, group (a)):

- the history journeys (US7.1 - US7.4) and the parent assertions owed by the T098 journeys
  (M-S, Q6, Q7) → T174;
- revoke and removal security events (US7.7) → T395;
- retention and the job sweep (US7.9, US7.10) → T175.

Unmarked journeys (US7.5, US7.6, US7.8) already hold and stay as regressions. Contract details
are in tests/api/audit/test_history_visibility.py (T172).
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.audit.public import verify_policy_audit_chain
from ogk.platform.clock import FakeClock
from tests._support.accounts import API, login_http
from tests.api.devices.conftest import Household, remove, revoke, security_events
from tests.api.policies.conftest import (
    child_view_headers,
    content,
    enrolled,
    publish,
    publish_override,
    remove_override,
)
from tests.api.policies.test_child_view_policy_minimal import backfilled_child

pytestmark = pytest.mark.req(
    "FR-073",
    "FR-074",
    "FR-075",
    "FR-076",
    "FR-076a",
    "FR-077",
    "FR-122",
    "FR-123",
    "FR-124",
    "FR-125",
    "SC-030",
    "SC-031",
    "SC-032",
)

ADDRESS = "testclient"  # the TestClient's peer, recorded as the request's client address
SECURITY_TYPES = ("LOGIN_FAILED", "ACCOUNT_LOCKED", "DEVICE_REVOKED", "DEVICE_REMOVED")


# ----------------------------------------------------------------------------- helpers
def parent_history(
    client: TestClient, household: Household, child_id: str | None = None, **params: Any
) -> Any:
    return client.get(
        f"{API}/children/{child_id or household.child_id}/policy-history",
        params=params,
        headers=household.session.headers(),
    )


def child_history(client: TestClient, headers: dict[str, str], **params: Any) -> Any:
    return client.get(f"{API}/child-view/policy-history", params=params, headers=headers)


def all_pages(fetch: Any, limit: int = 2) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": limit}
        if cursor is not None:
            params["cursor"] = cursor
        response = fetch(**params)
        assert response.status_code == 200, response.text
        page = response.json()
        items.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return items


def stored_ids(db: sqlite3.Connection, child_id: str, device_id: str | None = None) -> list[str]:
    sql = "SELECT id FROM policy_audit_records WHERE child_id = ?"
    args: tuple[str, ...] = (child_id,)
    if device_id is not None:
        sql += " AND device_id = ?"
        args += (device_id,)
    rows = db.execute(sql + " ORDER BY seq DESC", args).fetchall()
    return [str(uuid.UUID(str(r[0]))) for r in rows]


def policy_audit_count(db: sqlite3.Connection) -> int:
    return int(db.execute("SELECT count(*) FROM policy_audit_records").fetchone()[0])


def add_security_event(db: sqlite3.Connection, occurred_at: dt.datetime) -> str:
    event_id = str(uuid.uuid4())
    stamp = occurred_at.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    db.execute(
        "INSERT INTO security_events (id, type, user_id, device_id, occurred_at, source_ip_enc,"
        " reason_code, created_at) VALUES (?, 'LOGIN_FAILED', NULL, NULL, ?, NULL, NULL, ?)",
        (event_id, stamp, stamp),
    )
    return event_id


def security_event_ids(db: sqlite3.Connection) -> set[str]:
    return {str(r[0]) for r in db.execute("SELECT id FROM security_events").fetchall()}


def a_history(bclient: TestClient, home: Household) -> tuple[str, str]:
    """Child policy v2, an override created and republished on device A, an override on device B
    that is then removed; A is revoked and B removed afterwards."""
    a, b = enrolled(bclient, home), enrolled(bclient, home)
    assert publish(bclient, home, 1, content(weekday_quota_min=90)).status_code == 201
    assert (
        publish_override(bclient, home, a.device_id, 0, content(weekday_quota_min=30)).status_code
        == 201
    )
    assert (
        publish_override(bclient, home, a.device_id, 1, content(weekday_quota_min=31)).status_code
        == 201
    )
    assert (
        publish_override(bclient, home, b.device_id, 0, content(weekday_quota_min=20)).status_code
        == 201
    )
    assert remove_override(bclient, home, b.device_id).status_code == 204
    assert revoke(bclient, home, a.device_id).status_code == 200
    assert remove(bclient, home, b.device_id).status_code == 204
    return a.device_id, b.device_id


# ----------------------------------------------------------------------------- A. parent
@pytest.mark.red(story="US7", task="T174")
def test_us7_1_the_parent_reads_every_change_of_the_child_newest_first(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    a, b = a_history(bclient, home)

    items = all_pages(lambda **p: parent_history(bclient, home, **p))
    assert [e["id"] for e in items] == stored_ids(db, home.child_id)
    assert {e["device_id"] for e in items} >= {a, b}  # a revoked and a removed device included
    assert all(e["source_ip"] == ADDRESS for e in items)
    assert all(e["actor_role"] == "PARENT" for e in items)

    only_b = all_pages(lambda **p: parent_history(bclient, home, device_id=b, **p))
    assert [e["id"] for e in only_b] == stored_ids(db, home.child_id, b)
    assert [e["action"] for e in only_b] == ["OVERRIDE_REMOVED", "OVERRIDE_CREATED"]
    assert only_b[0]["new_value"] is None  # back to the child policy (contract)


@pytest.mark.red(story="US7", task="T174")
def test_us7_2_a_system_record_has_no_actor_id_and_no_address(
    business_app: Any, bclient: TestClient, home: Household
) -> None:
    older = backfilled_child(business_app, home)
    assert publish(bclient, older, 1, content(weekday_quota_min=5)).status_code == 201

    response = parent_history(bclient, older)
    assert response.status_code == 200, response.text
    newest, system = response.json()["items"]
    assert (newest["actor_role"], newest["source_ip"]) == ("PARENT", ADDRESS)
    assert (system["actor_role"], system["actor_user_id"], system["source_ip"]) == (
        "SYSTEM",
        None,
        None,
    )
    assert "origin" not in system  # stored, not returned (decided 2026-12-13)


@pytest.mark.red(story="US7", task="T174")
def test_us7_3_other_households_admins_and_the_child_view_are_refused(
    bclient: TestClient, home: Household, neighbour: Household, admin: Any
) -> None:
    mine, theirs = enrolled(bclient, home), enrolled(bclient, neighbour)
    # Positive control on the same route: the owner reads it.
    assert parent_history(bclient, home).status_code == 200

    other = bclient.get(
        f"{API}/children/{home.child_id}/policy-history", headers=neighbour.session.headers()
    )
    assert other.status_code == 404
    assert parent_history(bclient, home, device_id=theirs.device_id).status_code == 404
    assert parent_history(bclient, home, device_id=mine.device_id).status_code == 200
    as_admin = bclient.get(
        f"{API}/children/{home.child_id}/policy-history", headers=admin.headers()
    )
    assert as_admin.status_code == 403
    as_child = bclient.get(
        f"{API}/children/{home.child_id}/policy-history",
        headers=child_view_headers(bclient, mine),
    )
    assert as_child.status_code == 401


# ----------------------------------------------------------------------------- B. child
@pytest.mark.red(story="US7", task="T174")
def test_us7_4_the_child_sees_exactly_what_the_parent_sees(
    bclient: TestClient, home: Household
) -> None:
    viewer = enrolled(bclient, home)
    a_history(bclient, home)
    child = child_view_headers(bclient, viewer)

    parent_items = all_pages(lambda **p: parent_history(bclient, home, **p))
    child_items = all_pages(lambda **p: child_history(bclient, child, **p))
    assert child_items == parent_items  # records, order and content, source addresses included
    assert all(e["source_ip"] == ADDRESS for e in child_items)


# ----------------------------------------------------------------------------- owed by T098
@pytest.mark.red(story="US7", task="T174")
def test_ms_the_only_entry_is_the_parents_creation_with_its_address(
    bclient: TestClient, home: Household
) -> None:
    response = parent_history(bclient, home)
    assert response.status_code == 200, response.text
    (created,) = response.json()["items"]
    assert (created["action"], created["actor_role"]) == ("POLICY_CREATED", "PARENT")
    assert created["actor_user_id"] == str(home.session.user_id)
    assert created["source_ip"] == ADDRESS


@pytest.mark.red(story="US7", task="T174")
def test_q6_a_foreign_publish_leaves_exactly_the_owners_three_records(
    bclient: TestClient, home: Household, neighbour: Household
) -> None:
    for expected in (1, 2):
        assert (
            publish(bclient, home, expected, content(weekday_quota_min=expected)).status_code == 201
        )
    foreign = bclient.post(
        f"{API}/children/{home.child_id}/policy/versions",
        json={"expected_version": 3, "content": content()},
        headers=neighbour.session.headers(),
    )
    assert foreign.status_code == 404

    items = parent_history(bclient, home).json()["items"]
    assert [(e["action"], e["policy_version"]) for e in items] == [
        ("POLICY_PUBLISHED", 3),
        ("POLICY_PUBLISHED", 2),
        ("POLICY_CREATED", 1),
    ]
    assert all(e["source_ip"] == ADDRESS for e in items)


@pytest.mark.red(story="US7", task="T174")
def test_q7_the_override_history_shows_actor_address_and_values(
    bclient: TestClient, home: Household
) -> None:
    device = enrolled(bclient, home)
    for expected in (0, 1):
        body = content(weekday_quota_min=30 + expected)
        assert publish_override(bclient, home, device.device_id, expected, body).status_code == 201
    assert remove_override(bclient, home, device.device_id).status_code == 204

    items = parent_history(bclient, home, device_id=device.device_id).json()["items"]
    actions = [e["action"] for e in items]
    assert actions.count("OVERRIDE_CREATED") == 1
    assert actions.count("OVERRIDE_REMOVED") == 1
    assert all(e["source_ip"] == ADDRESS and e["actor_role"] == "PARENT" for e in items)
    assert any(e["previous_value"] and e["new_value"] for e in items)


# ----------------------------------------------------------------------------- C. integrity
def test_us7_5_the_record_is_saved_with_the_change(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    before = policy_audit_count(db)
    assert publish(bclient, home, 1, content(weekday_quota_min=60)).status_code == 201
    assert policy_audit_count(db) == before + 1


def test_us7_6_records_cannot_be_changed_and_the_chain_verifies(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    assert publish(bclient, home, 1, content(weekday_quota_min=60)).status_code == 201
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("UPDATE policy_audit_records SET action = 'POLICY_CREATED'")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("DELETE FROM policy_audit_records")
    container = business_app.state.container
    assert container.uow.run(
        lambda uow: verify_policy_audit_chain(uow, container.business.audit, home.session.user_id),
        write=False,
    )


# ----------------------------------------------------------------------------- D. security
@pytest.mark.red(story="US7", task="T395")
def test_us7_7_a_revoke_and_a_removal_are_security_events(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    first, second = enrolled(bclient, home), enrolled(bclient, home)
    assert revoke(bclient, home, first.device_id).status_code == 200
    assert remove(bclient, home, second.device_id).status_code == 204

    (revoked,) = security_events(db, "DEVICE_REVOKED")
    (removed,) = security_events(db, "DEVICE_REMOVED")
    parent = str(home.session.user_id)
    assert (str(uuid.UUID(revoked["user_id"])), str(uuid.UUID(revoked["device_id"]))) == (
        parent,
        first.device_id,
    )
    assert (str(uuid.UUID(removed["user_id"])), str(uuid.UUID(removed["device_id"]))) == (
        parent,
        second.device_id,
    )
    assert revoked["source_ip_enc"] is not None
    assert revoked["reason_code"] == removed["reason_code"] == "PARENT"


def test_us7_8_security_events_never_reach_the_child_view(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device = enrolled(bclient, home)
    child = child_view_headers(bclient, device)
    login_http(bclient, "nobody@example.test", "Wrong-Password-1")
    assert security_events(db, "LOGIN_FAILED")

    for path in ("me", "screen-time", "policy", "policy-history"):
        response = bclient.get(f"{API}/child-view/{path}", headers=child)
        assert not any(kind in response.text for kind in SECURITY_TYPES), path


# ----------------------------------------------------------------------------- retention
@pytest.mark.red(story="US7", task="T175")
def test_us7_9_security_events_older_than_a_year_are_deleted(
    business_app: Any, db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    real = dt.datetime.now(dt.UTC)
    earlier, later = min(real, fake_clock.now()), max(real, fake_clock.now())
    old = add_security_event(db, earlier - dt.timedelta(days=366))
    recent = add_security_event(db, later - dt.timedelta(days=364))

    jobs = business_app.state.container.jobs
    assert "retention_security" in jobs.names
    assert jobs.run_once("retention_security")
    remaining = security_event_ids(db)
    assert old not in remaining
    assert recent in remaining


@pytest.mark.red(story="US7", task="T175")
def test_us7_10_no_job_deletes_a_policy_audit_record(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    a_history(bclient, home)
    before = policy_audit_count(db)

    jobs = business_app.state.container.jobs
    assert "retention_security" in jobs.names
    for name in jobs.names:
        assert jobs.run_once(name), name
    assert policy_audit_count(db) == before
