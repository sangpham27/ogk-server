"""What a child-view token can and cannot reach (task T205; US10.11; FR-008, FR-011).

Red until T208 where the new read routes are needed: the child view sees only its own child's
requests, and a parent's request route is 401 for it; red until T437 for the decisions.
Unmarked where it already holds: a child view cannot change a policy and any parent write is 401.
A revoked or removed device's child-view token is 401 on submitting and on the list.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import API
from tests.acceptance.test_q15_requests import agent_with_view, child_list, submit, submitted
from tests.api.conftest import Contract
from tests.api.devices.conftest import Household, remove, revoke

pytestmark = [pytest.mark.security, pytest.mark.req("FR-008", "FR-011")]


def test_the_child_view_sees_only_its_own_childs_requests(
    bclient: TestClient, home: Household, neighbour: Household
) -> None:
    _, mine = agent_with_view(bclient, home)
    _, theirs = agent_with_view(bclient, neighbour)
    own = submitted(bclient, mine, "ADDITIONAL_TIME")["id"]
    submitted(bclient, theirs, "ADDITIONAL_TIME")
    assert [i["id"] for i in child_list(bclient, mine).json()["items"]] == [own]


def test_a_parents_request_routes_are_closed_to_the_child_view(
    bclient: TestClient, home: Household, contract: type[Contract]
) -> None:
    _, child = agent_with_view(bclient, home)
    made = submitted(bclient, child, "ADDITIONAL_TIME")["id"]
    url = f"{API}/child-requests/{made}"
    assert bclient.get(url, headers=home.session.headers()).status_code == 200  # positive control
    contract.assert_error(bclient.get(url, headers=child), 401, "UNAUTHENTICATED")
    contract.assert_error(
        bclient.get(f"{API}/children/{home.child_id}/requests", headers=child), 401,
        "UNAUTHENTICATED",
    )  # fmt: skip


@pytest.mark.red(story="US10", task="T437")
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_the_child_view_cannot_decide_a_request(
    bclient: TestClient, home: Household, contract: type[Contract], decision: str
) -> None:
    _, child = agent_with_view(bclient, home)
    made = submitted(bclient, child, "ADDITIONAL_TIME")["id"]
    url = f"{API}/child-requests/{made}/{decision}"
    contract.assert_error(bclient.post(url, json={}, headers=child), 401, "UNAUTHENTICATED")
    decided = bclient.post(url, json={}, headers=home.session.headers())
    assert decided.status_code == 200  # positive control: the parent decides it


def test_the_child_view_cannot_write_a_parents_resources(
    bclient: TestClient, home: Household, contract: type[Contract]
) -> None:
    agent, child = agent_with_view(bclient, home)
    writes = [
        ("POST", f"{API}/children/{home.child_id}/policy/versions",
         {"expected_version": 1, "content": {}}),
        ("POST", f"{API}/children",
         {"display_name": "X", "age_band": "UNDER_6", "time_zone": "UTC"}),
        ("POST", f"{API}/devices/{agent.device_id}/commands", {"type": "LOCK"}),
        ("PATCH", f"{API}/devices/{agent.device_id}", {"name": "X", "version": 1}),
        ("DELETE", f"{API}/children/{home.child_id}", None),
    ]  # fmt: skip
    for method, url, body in writes:
        response = bclient.request(method, url, json=body, headers=child)
        contract.assert_error(response, 401, "UNAUTHENTICATED")


@pytest.mark.parametrize("action", ["revoke", "remove"])
def test_a_revoked_or_removed_devices_child_view_cannot_submit(
    bclient: TestClient, home: Household, contract: type[Contract], action: str
) -> None:
    agent, child = agent_with_view(bclient, home)
    assert submit(bclient, child, "ADDITIONAL_TIME").status_code == 201  # positive control
    change = revoke if action == "revoke" else remove
    assert change(bclient, home, agent.device_id).status_code in (200, 204)
    contract.assert_error(submit(bclient, child, "ADDITIONAL_TIME"), 401, "UNAUTHENTICATED")
    contract.assert_error(child_list(bclient, child), 401, "UNAUTHENTICATED")
