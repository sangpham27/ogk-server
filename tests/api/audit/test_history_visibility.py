"""``GET /children/{child_id}/policy-history`` against the contract (task T172; US7.1 - US7.4;
FR-122, FR-123, SC-030; Contract Pack v1.6.0 ``listPolicyHistory``; research R-81, R-82).

The parent reads every record of the child policy and of every override of the child's devices
(ACTIVE, REVOKED, REMOVED, and purged ones its records name), newest first, in cursor pages;
``device_id`` narrows to one device. The child view returns exactly the same pages. Every
function that expects a refusal first reads the same route as its owner (positive control), so
it fails until the route exists (analysis H4); the error body is not relied on for that.

A bad cursor is 422 ``INVALID_CURSOR``, the project's pagination error (``InvalidCursor``), as on
every paginated route. A deleted child (404) arrives with child deletion in User Story 8.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API, active_parent, create_child, sign_in
from tests.api.devices.conftest import Household, remove, revoke
from tests.api.policies.conftest import (
    child_view_headers,
    content,
    enrolled,
    publish,
    publish_override,
    remove_override,
)
from tests.api.policies.test_child_view_policy_minimal import backfilled_child

pytestmark = [pytest.mark.api, pytest.mark.req("FR-122", "FR-123", "FR-075", "SC-030")]

ADDRESS = "testclient"


def history(client: TestClient, household: Household, **params: Any) -> Any:
    child_id = params.pop("child_id", household.child_id)
    return client.get(
        f"{API}/children/{child_id}/policy-history",
        params=params,
        headers=household.session.headers(),
    )


def pages(fetch: Any, limit: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    seen_cursors = 0
    while True:
        params: dict[str, Any] = {"limit": limit}
        if cursor is not None:
            params["cursor"] = cursor
        response = fetch(**params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["items"]) <= limit
        items.extend(body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            return items
        seen_cursors += 1
        assert seen_cursors < 100


def stored(db: sqlite3.Connection, child_id: str, device_id: str | None = None) -> list[str]:
    sql = "SELECT id FROM policy_audit_records WHERE child_id = ?"
    args: tuple[str, ...] = (child_id,)
    if device_id is not None:
        sql += " AND device_id = ?"
        args += (device_id,)
    return [str(uuid.UUID(str(r[0]))) for r in db.execute(sql + " ORDER BY seq DESC", args)]


def overrides(client: TestClient, household: Household) -> tuple[str, str, str]:
    """Three devices with override records: A stays ACTIVE, B is revoked, C removed."""
    a, b, c = (enrolled(client, household) for _ in range(3))
    assert publish(client, household, 1, content(weekday_quota_min=90)).status_code == 201
    for device in (a, b, c):
        body = content(weekday_quota_min=30)
        assert publish_override(client, household, device.device_id, 0, body).status_code == 201
    assert remove_override(client, household, c.device_id).status_code == 204
    assert revoke(client, household, b.device_id).status_code == 200
    assert remove(client, household, c.device_id).status_code == 204
    return a.device_id, b.device_id, c.device_id


# ----------------------------------------------------------------------------- reading
def test_the_parent_reads_every_record_newest_first_in_valid_pages(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    overrides(bclient, home)
    page = contract.assert_matches(history(bclient, home), "PolicyAuditPage", 200)
    assert [e["id"] for e in page["items"]] == stored(db, home.child_id)
    assert page["next_cursor"] is None
    for record in page["items"]:
        assert "origin" not in record
        assert (record["actor_role"], record["source_ip"]) == ("PARENT", ADDRESS)

    for limit in (1, 2, 3):
        walked = pages(lambda **p: history(bclient, home, **p), limit)
        assert [e["id"] for e in walked] == stored(db, home.child_id)  # no gap, no repeat


def test_the_device_filter_accepts_the_childs_devices_in_every_status(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    for device_id in overrides(bclient, home):  # ACTIVE, REVOKED, REMOVED
        response = history(bclient, home, device_id=device_id)
        assert response.status_code == 200, response.text
        ids = [e["id"] for e in response.json()["items"]]
        assert ids == stored(db, home.child_id, device_id)
        assert ids
        assert {e["device_id"] for e in response.json()["items"]} == {device_id}


def test_the_device_filter_accepts_a_purged_device_its_records_name(
    business_app: Any,
    bclient: TestClient,
    admin: Any,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    account = active_parent(business_app, bclient, admin, "purged@example.test")
    created = create_child(bclient, sign_in(business_app, account.email, account.password))
    assert created.status_code == 201, created.text
    child_id = created.json()["id"]
    household = Household(sign_in(business_app, account.email, account.password), child_id)
    _, _, removed = overrides(bclient, household)

    fake_clock.advance(days=92)  # past the 90 days and the credentials' expiry + 24 h
    jobs = business_app.state.container.jobs
    assert jobs.run_once("cleanup_auth")
    assert jobs.run_once("purge_removed_devices")
    gone = db.execute("SELECT count(*) FROM devices WHERE id = ?", (removed,)).fetchone()[0]
    assert gone == 0  # purged; its policy records stay (life of the parent account)

    again = Household(sign_in(business_app, account.email, account.password), child_id)
    response = history(bclient, again, device_id=removed)
    assert response.status_code == 200, response.text
    assert [e["id"] for e in response.json()["items"]] == stored(db, child_id, removed)


def test_a_system_record_has_no_actor_id_and_no_address(
    business_app: Any, bclient: TestClient, home: Household, contract: Any
) -> None:
    older = backfilled_child(business_app, home)
    page = contract.assert_matches(history(bclient, older), "PolicyAuditPage", 200)
    (system,) = page["items"]
    assert (system["actor_role"], system["actor_user_id"], system["source_ip"]) == (
        "SYSTEM",
        None,
        None,
    )


# ----------------------------------------------------------------------------- refusals
def test_another_households_child_or_device_is_404(
    bclient: TestClient, home: Household, neighbour: Household, contract: Any
) -> None:
    theirs = enrolled(bclient, neighbour)
    sibling = sibling_device(bclient, home)
    assert history(bclient, home).status_code == 200  # positive control

    contract.assert_error(history(bclient, home, child_id=neighbour.child_id), 404, "NOT_FOUND")
    contract.assert_error(history(bclient, home, device_id=theirs.device_id), 404, "NOT_FOUND")
    contract.assert_error(history(bclient, home, device_id=sibling), 404, "NOT_FOUND")
    contract.assert_error(history(bclient, home, device_id=str(uuid.uuid4())), 404, "NOT_FOUND")


def sibling_device(client: TestClient, household: Household) -> str:
    """A device of the household's second child: not this child's device."""
    created = create_child(client, household.session)
    assert created.status_code == 201, created.text
    other = Household(household.session, created.json()["id"])
    return enrolled(client, other).device_id


def test_an_admin_is_403_and_a_child_view_token_401(
    bclient: TestClient, home: Household, admin: Any, contract: Any
) -> None:
    device = enrolled(bclient, home)
    assert history(bclient, home).status_code == 200  # positive control
    url = f"{API}/children/{home.child_id}/policy-history"

    contract.assert_error(bclient.get(url, headers=admin.headers()), 403, "ROLE_NOT_PERMITTED")
    child = child_view_headers(bclient, device)
    assert bclient.get(url, headers=child).status_code == 401


def test_a_bad_cursor_is_refused(bclient: TestClient, home: Household, contract: Any) -> None:
    assert history(bclient, home).status_code == 200  # positive control
    contract.assert_error(history(bclient, home, cursor="not-a-cursor"), 422, "INVALID_CURSOR")


# ----------------------------------------------------------------------------- SC-030
def test_the_child_view_returns_exactly_the_parents_pages(
    bclient: TestClient, home: Household
) -> None:
    viewer = enrolled(bclient, home)
    overrides(bclient, home)
    child = child_view_headers(bclient, viewer)

    for limit in (2, 50):
        parent = pages(lambda **p: history(bclient, home, **p), limit)
        seen = pages(
            lambda **p: bclient.get(f"{API}/child-view/policy-history", params=p, headers=child),
            limit,
        )
        assert seen == parent
