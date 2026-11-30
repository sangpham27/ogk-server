"""Children endpoints against contracts/openapi.yaml (tasks T059; FR-012, FR-013; R-31)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import (
    API,
    Session,
    active_parent,
    bootstrap_admin,
    create_child,
    sign_in,
)

pytestmark = pytest.mark.api


@pytest.fixture
def parent(business_app: Any, bclient: TestClient) -> Session:
    admin_account = bootstrap_admin(business_app)
    admin = sign_in(business_app, admin_account.email, admin_account.password)
    account = active_parent(business_app, bclient, admin, "parent@example.com")
    return sign_in(business_app, account.email, account.password)


@pytest.mark.req("FR-012")
def test_create_get_and_list_a_child(bclient: TestClient, parent: Session, contract: Any) -> None:
    created = contract.assert_matches(create_child(bclient, parent), "Child", status=201)
    assert created["display_name"] == "Kid"
    assert created["age_band"] == "AGE_6_11"
    assert created["time_zone"] == "Europe/Berlin"
    assert created["version"] == 1
    assert created["created_at"] == "2026-11-29T08:00:00.000Z"
    one = bclient.get(f"{API}/children/{created['id']}", headers=parent.headers())
    assert contract.assert_matches(one, "Child", status=200) == created
    page = contract.assert_matches(
        bclient.get(f"{API}/children", headers=parent.headers()), "ChildPage", status=200
    )
    assert page == {"items": [created], "next_cursor": None}


@pytest.mark.req("FR-012")
def test_an_idempotent_replay_returns_the_current_child(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    key = str(uuid.uuid4())
    first = create_child(bclient, parent, key=key)
    assert first.status_code == 201
    assert "Idempotent-Replayed" not in first.headers
    renamed = bclient.patch(
        f"{API}/children/{first.json()['id']}",
        json={"display_name": "Renamed", "version": 1},
        headers=parent.headers(),
    )
    assert renamed.status_code == 200
    replay = create_child(bclient, parent, key=key)
    body = contract.assert_matches(replay, "Child", status=200)
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert body["id"] == first.json()["id"]
    assert body["display_name"] == "Renamed"  # the current state, not the original response
    listed = bclient.get(f"{API}/children", headers=parent.headers()).json()["items"]
    assert len(listed) == 1


@pytest.mark.req("FR-012")
def test_the_same_key_with_a_different_body_is_rejected(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    key = str(uuid.uuid4())
    assert create_child(bclient, parent, key=key).status_code == 201
    other = create_child(bclient, parent, key=key, display_name="Other")
    error = contract.assert_error(other, 422, "IDEMPOTENCY_KEY_REUSED")
    assert error["details"] == [{"field": "Idempotency-Key", "issue": "IDEMPOTENCY_KEY_REUSED"}]
    assert len(bclient.get(f"{API}/children", headers=parent.headers()).json()["items"]) == 1


def test_an_idempotency_key_must_be_a_uuid(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    contract.assert_error(create_child(bclient, parent, key="not-a-uuid"), 422, "VALIDATION_FAILED")


def test_without_a_key_every_create_is_a_new_child(bclient: TestClient, parent: Session) -> None:
    assert create_child(bclient, parent).json()["id"] != create_child(bclient, parent).json()["id"]


@pytest.mark.req("FR-013")
@pytest.mark.parametrize(
    "extra",
    [
        {"birth_date": "2016-04-01"},
        {"school": "Elm Street Primary"},
        {"photo": "data:image/png"},
        {"full_name": "Alex Example"},
        {"email": "kid@example.com"},
        {"phone": "+15550100"},
    ],
)
def test_personal_data_beyond_the_minimal_profile_is_rejected(
    bclient: TestClient, parent: Session, contract: Any, extra: dict[str, str]
) -> None:
    body = {"display_name": "Kid", "age_band": "AGE_6_11", "time_zone": "UTC", **extra}
    r = bclient.post(f"{API}/children", json=body, headers=parent.headers())
    error = contract.assert_error(r, 422, "VALIDATION_FAILED")
    assert next(iter(extra.values())) not in r.text
    assert [d["field"] for d in error["details"]] == list(extra)
    assert bclient.get(f"{API}/children", headers=parent.headers()).json()["items"] == []


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"display_name": "", "age_band": "AGE_6_11", "time_zone": "UTC"}, "display_name"),
        ({"display_name": "Kid", "age_band": "ADULT", "time_zone": "UTC"}, "age_band"),
        ({"display_name": "Kid", "age_band": "AGE_6_11", "time_zone": "Mars/Base"}, "time_zone"),
        ({"display_name": "Kid", "age_band": "AGE_6_11"}, "time_zone"),
    ],
)
def test_invalid_profiles_are_rejected(
    bclient: TestClient, parent: Session, contract: Any, body: dict[str, Any], field: str
) -> None:
    r = bclient.post(f"{API}/children", json=body, headers=parent.headers())
    error = contract.assert_error(r, 422, "VALIDATION_FAILED")
    assert field in [d["field"] for d in error["details"]]


@pytest.mark.req("FR-012")
def test_updates_use_optimistic_concurrency(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    child = create_child(bclient, parent).json()
    url = f"{API}/children/{child['id']}"
    r = bclient.patch(url, json={"age_band": "AGE_12_14", "version": 1}, headers=parent.headers())
    updated = contract.assert_matches(r, "Child", status=200)
    assert (updated["age_band"], updated["version"]) == ("AGE_12_14", 2)
    stale = bclient.patch(
        url, json={"display_name": "Late", "version": 1}, headers=parent.headers()
    )
    error = contract.assert_error(stale, 409, "VERSION_CONFLICT")
    assert error["details"] == [{"context": {"current_version": 2}}]
    assert bclient.get(url, headers=parent.headers()).json()["display_name"] == "Kid"


@pytest.mark.req("FR-013")
@pytest.mark.parametrize(
    "body", [{"display_name": "X"}, {"version": 1, "birth_date": "2016-01-01"}, {"version": 0}]
)
def test_invalid_updates_are_rejected(
    bclient: TestClient, parent: Session, contract: Any, body: dict[str, Any]
) -> None:
    child = create_child(bclient, parent).json()
    r = bclient.patch(f"{API}/children/{child['id']}", json=body, headers=parent.headers())
    contract.assert_error(r, 422, "VALIDATION_FAILED")


def test_unknown_children_are_not_found(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    missing = f"{API}/children/{uuid.uuid4()}"
    contract.assert_error(bclient.get(missing, headers=parent.headers()), 404, "NOT_FOUND")
    contract.assert_error(
        bclient.patch(missing, json={"version": 1}, headers=parent.headers()), 404, "NOT_FOUND"
    )


@pytest.mark.req("FR-012")
def test_the_list_is_paginated(
    bclient: TestClient, parent: Session, contract: Any, fake_clock: FakeClock
) -> None:
    ids = []
    for n in range(5):
        ids.append(create_child(bclient, parent, display_name=f"Kid {n}").json()["id"])
        fake_clock.advance(seconds=1)
    seen: list[str] = []
    params: dict[str, Any] = {"limit": 2}
    while True:
        page = contract.assert_matches(
            bclient.get(f"{API}/children", params=params, headers=parent.headers()),
            "ChildPage",
            status=200,
        )
        assert len(page["items"]) <= 2
        seen += [item["id"] for item in page["items"]]
        if page["next_cursor"] is None:
            break
        params["cursor"] = page["next_cursor"]
    assert seen == ids  # creation order, no duplicates or gaps
    for limit in (0, 101):
        r = bclient.get(f"{API}/children", params={"limit": limit}, headers=parent.headers())
        contract.assert_error(r, 422, "VALIDATION_FAILED")


def test_children_routes_require_a_parent_session(
    business_app: Any, bclient: TestClient, contract: Any
) -> None:
    contract.assert_error(bclient.get(f"{API}/children"), 401, "UNAUTHENTICATED")
    account = bootstrap_admin(business_app)
    admin = sign_in(business_app, account.email, account.password)
    contract.assert_error(
        bclient.get(f"{API}/children", headers=admin.headers()), 403, "ROLE_NOT_PERMITTED"
    )
