"""The child's own policy and policy history, read-only (task T332; US3.23; FR-011, FR-075).

- ``GET /child-view/policy``: the ``PolicyView`` governing the token's own device: its active
  override, otherwise its child's policy.
- ``GET /child-view/policy-history``: a ``PolicyAuditPage`` of that child's
  ``policy_audit_records`` only (no sibling's, no other household's), paginated with ``limit``
  and ``cursor``; ``source_ip`` is the request's address on every parent entry, as the parent
  sees it, and ``null`` only on the 0005 backfill's ``SYSTEM`` entry (Contract Pack v1.6.0,
  changed by User Story 7, T391).
- Only a child-view token is accepted: a parent session or a device token is 401 on both. No
  route parameter can reach another child, and reading writes no audit record.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import sqlite3
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.households.domain.child import Child
from ogk.modules.households.infrastructure.repositories import SqlChildRepository
from tests._support.accounts import API, create_child
from tests.api.devices.conftest import EnrolledDevice, Household, enroll, enroll_new, new_code
from tests.api.policies.conftest import (
    DEFAULT_CONTENT,
    bearer,
    child_view_headers,
    content,
    count,
    enrolled,
    publish,
    publish_override,
)

pytestmark = [pytest.mark.api, pytest.mark.req("FR-011", "FR-075")]

ROOT = Path(__file__).resolve().parents[3]
POLICY = f"{API}/child-view/policy"
HISTORY = f"{API}/child-view/policy-history"


def migration_0005() -> ModuleType:
    path = ROOT / "migrations" / "versions" / "0005_policies.py"
    spec = importlib.util.spec_from_file_location("migration_0005_policies_t332", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def backfilled_child(app: Any, household: Household) -> Household:
    """A child stored without ``CreateChild`` (as before US3), then given its default policy by
    the 0005 backfill step: its first policy record is the backfill's ``SYSTEM`` entry."""
    container = app.state.container
    child = Child.create(
        child_id=uuid.uuid4(),
        parent_id=household.session.user_id,
        display_name="Older kid",
        age_band="AGE_12_14",
        time_zone="Europe/Berlin",
        now=container.clock.now(),
    )
    container.uow.run(
        lambda uow: SqlChildRepository(uow.session, container.business.cipher).add(
            child, idempotency_key=None, request_hash=None
        )
    )
    with container.engine.begin() as connection:
        created = migration_0005().backfill_default_policies(connection, dt.datetime.now(dt.UTC))
    assert created == 1
    return Household(household.session, str(child.id))


def device_of(client: TestClient, household: Household) -> EnrolledDevice:
    response = enroll(client, new_code(client, household), fingerprint=f"fp-{uuid.uuid4().hex}")
    assert response.status_code == 201, response.text
    body = response.json()
    return EnrolledDevice(body["device_id"], body["access_token"], body["refresh_token"])


def history(client: TestClient, headers: dict[str, str], **params: Any) -> Any:
    return client.get(HISTORY, params=params, headers=headers)


# ----------------------------------------------------------------------------- policy
def test_the_child_reads_the_policy_governing_its_device(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    device, sibling_device = enrolled(bclient, home), enrolled(bclient, home)
    child = child_view_headers(bclient, device)

    body = contract.assert_matches(bclient.get(POLICY, headers=child), "PolicyView", 200)
    assert (body["scope"], body["version"], body["content"]) == ("CHILD", 1, DEFAULT_CONTENT)

    assert publish(bclient, home, 1, content(weekday_quota_min=90)).status_code == 201
    later = bclient.get(POLICY, headers=child).json()
    assert (later["version"], later["content"]["weekday_quota_min"]) == (2, 90)

    override = content(weekday_quota_min=30)
    assert publish_override(bclient, home, device.device_id, 0, override).status_code == 201
    governed = contract.assert_matches(bclient.get(POLICY, headers=child), "PolicyView", 200)
    assert (governed["scope"], governed["version"], governed["content"]) == ("DEVICE", 1, override)
    other = bclient.get(POLICY, headers=child_view_headers(bclient, sibling_device)).json()
    assert (other["scope"], other["content"]["weekday_quota_min"]) == ("CHILD", 90)


# ----------------------------------------------------------------------------- history
def test_the_history_is_the_own_childs_records_only_with_their_addresses(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    contract: Any,
) -> None:
    older = backfilled_child(business_app, home)
    for expected in (1, 2):
        assert (
            publish(bclient, older, expected, content(weekday_quota_min=expected)).status_code
            == 201
        )
    assert publish(bclient, home, 1, content(weekday_quota_min=99)).status_code == 201  # sibling
    assert publish(bclient, neighbour, 1, content()).status_code == 201  # other household
    child = child_view_headers(bclient, device_of(bclient, older))

    page = contract.assert_matches(history(bclient, child), "PolicyAuditPage", 200)
    items = page["items"]
    assert page["next_cursor"] is None
    assert [(e["action"], e["actor_role"], e["policy_version"]) for e in items] == [
        ("POLICY_PUBLISHED", "PARENT", 3),
        ("POLICY_PUBLISHED", "PARENT", 2),
        ("POLICY_CREATED", "SYSTEM", 1),
    ]  # newest first
    assert [e["source_ip"] for e in items] == ["testclient", "testclient", None]  # SYSTEM: none
    assert len({e["policy_id"] for e in items}) == 1
    system = items[-1]
    assert (system["actor_user_id"], system["previous_value"]) == (None, None)
    assert system["new_value"] == DEFAULT_CONTENT
    assert items[0]["previous_value"]["weekday_quota_min"] == 1
    assert items[0]["new_value"]["weekday_quota_min"] == 2
    assert items[0]["actor_user_id"] == str(home.session.user_id)


def test_the_history_is_paginated_with_limit_and_cursor(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    for expected in range(1, 5):
        assert (
            publish(bclient, home, expected, content(weekday_quota_min=expected)).status_code == 201
        )
    child = child_view_headers(bclient, enrolled(bclient, home))

    seen: list[int] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, Any] = {"limit": 2} if cursor is None else {"limit": 2, "cursor": cursor}
        page = contract.assert_matches(history(bclient, child, **params), "PolicyAuditPage", 200)
        assert len(page["items"]) <= 2
        seen += [e["policy_version"] for e in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert (seen, pages) == ([5, 4, 3, 2, 1], 3)
    contract.assert_error(history(bclient, child, cursor="not-a-cursor"), 422, "INVALID_CURSOR")


def test_an_override_removal_entry_has_no_content_as_its_new_value(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    """The removal's stored ``governed_by`` reference is not policy content; the child view shows
    the removed override as ``previous_value`` and ``null`` as ``new_value``."""
    device = enrolled(bclient, home)
    assert publish_override(bclient, home, device.device_id, 0, content()).status_code == 201
    removed = bclient.delete(
        f"{API}/devices/{device.device_id}/policy", headers=home.session.headers()
    )
    assert removed.status_code == 204
    page = contract.assert_matches(
        history(bclient, child_view_headers(bclient, device)), "PolicyAuditPage", 200
    )
    latest = page["items"][0]
    assert (latest["action"], latest["device_id"]) == ("OVERRIDE_REMOVED", device.device_id)
    assert (latest["previous_value"], latest["new_value"]) == (DEFAULT_CONTENT, None)


def test_an_override_removal_is_told_apart_by_its_action_not_by_a_null_new_value(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    """Contract Pack v1.3.4: ``new_value`` null never means "policy deleted". The entry's
    ``action`` says what happened: ``OVERRIDE_REMOVED`` names the device whose override ended
    and the override policy; the device falls back to its child's policy, which still exists."""
    device = enrolled(bclient, home)
    headers = child_view_headers(bclient, device)
    child_policy_id = bclient.get(POLICY, headers=headers).json()["policy_id"]
    created = publish_override(bclient, home, device.device_id, 0, content(weekday_quota_min=7))
    assert created.status_code == 201
    override_id = created.json()["policy"]["policy_id"]
    assert override_id != child_policy_id
    removed = bclient.delete(
        f"{API}/devices/{device.device_id}/policy", headers=home.session.headers()
    )
    assert removed.status_code == 204

    items = contract.assert_matches(history(bclient, headers), "PolicyAuditPage", 200)["items"]
    assert [(e["action"], e["policy_id"], e["device_id"]) for e in items] == [
        ("OVERRIDE_REMOVED", override_id, device.device_id),
        ("OVERRIDE_CREATED", override_id, device.device_id),
        ("POLICY_CREATED", child_policy_id, None),
    ]
    assert items[0]["new_value"] is None
    assert items[0]["previous_value"]["weekday_quota_min"] == 7
    # The child's own policy is untouched and governs the device again.
    governing = bclient.get(POLICY, headers=headers).json()
    assert (governing["policy_id"], governing["scope"]) == (child_policy_id, "CHILD")


# ----------------------------------------------------------------------------- access
def test_parent_sessions_and_device_tokens_are_401(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    device = enroll_new(bclient, home, fingerprint=f"fp-{uuid.uuid4().hex}")
    for headers in (home.session.headers(), bearer(device.access_token), {}):
        for path in (POLICY, HISTORY):
            contract.assert_error(bclient.get(path, headers=headers), 401, "UNAUTHENTICATED")


def test_no_parameter_reaches_another_child_and_reading_writes_nothing(
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    db: sqlite3.Connection,
) -> None:
    second = create_child(bclient, home.session, display_name="Sibling")
    assert second.status_code == 201
    sibling = Household(home.session, second.json()["id"])
    assert publish(bclient, sibling, 1, content(weekday_quota_min=5)).status_code == 201
    child = child_view_headers(bclient, enrolled(bclient, home))
    tables = ("policy_audit_records", "household_audit_records", "policy_versions", "policies")
    before = {t: count(db, t) for t in tables}
    state = db.execute("SELECT count(*) FROM device_policy_state").fetchone()[0]

    for params in (
        {"child_id": sibling.child_id},
        {"child_id": neighbour.child_id},
        {"device_id": str(uuid.uuid4())},
    ):
        policy = bclient.get(POLICY, params=params, headers=child)
        assert policy.status_code == 200
        assert policy.json()["content"] == DEFAULT_CONTENT  # still the own child's policy
        page = bclient.get(HISTORY, params=params, headers=child).json()
        assert [e["action"] for e in page["items"]] == ["POLICY_CREATED"]
    for path in (f"{POLICY}/{sibling.child_id}", f"{HISTORY}/{sibling.child_id}"):
        assert bclient.get(path, headers=child).status_code == 404
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert bclient.request(method, POLICY, headers=child).status_code == 405
        assert bclient.request(method, HISTORY, headers=child).status_code == 405
    assert {t: count(db, t) for t in tables} == before
    assert db.execute("SELECT count(*) FROM device_policy_state").fetchone()[0] == state
