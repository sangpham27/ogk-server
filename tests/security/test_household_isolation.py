"""Household isolation: another household's child is never visible (tasks T064).

FR-009, FR-012, NFR-004, SC-001, SC-010; R-28.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import (
    API,
    Session,
    active_parent,
    bootstrap_admin,
    create_child,
    sign_in,
)

pytestmark = [
    pytest.mark.security,
    pytest.mark.req("FR-009", "SC-001", "SC-010", "NFR-004", "FR-142"),
]


@pytest.fixture
def households(business_app: Any, bclient: TestClient) -> tuple[Session, Session]:
    admin_account = bootstrap_admin(business_app)
    admin = sign_in(business_app, admin_account.email, admin_account.password)
    a = active_parent(business_app, bclient, admin, "a@example.com")
    b = active_parent(business_app, bclient, admin, "b@example.com")
    return sign_in(business_app, a.email, a.password), sign_in(business_app, b.email, b.password)


def child_routes(child_id: str) -> list[tuple[str, str, dict[str, Any] | None]]:
    return [
        ("GET", f"/children/{child_id}", None),
        ("PATCH", f"/children/{child_id}", {"display_name": "Mine now", "version": 1}),
        ("PATCH", f"/children/{child_id}", {"version": 99}),
    ]


def comparable(response: Any) -> tuple[int, dict[str, Any]]:
    body = response.json()
    body["error"].pop("request_id")
    return response.status_code, body


def test_another_households_child_looks_exactly_like_a_missing_one(
    bclient: TestClient, households: tuple[Session, Session]
) -> None:
    a, b = households
    child = create_child(bclient, a, display_name="Secret").json()
    missing = str(uuid.uuid4())
    for (method, path, body), (_, missing_path, _) in zip(
        child_routes(child["id"]), child_routes(missing), strict=True
    ):
        theirs = bclient.request(method, f"{API}{path}", json=body, headers=b.headers())
        absent = bclient.request(method, f"{API}{missing_path}", json=body, headers=b.headers())
        assert theirs.status_code == 404, (method, path)
        assert comparable(theirs) == comparable(absent)
        assert "Secret" not in theirs.text
        assert child["id"] not in theirs.text
    unchanged = bclient.get(f"{API}/children/{child['id']}", headers=a.headers()).json()
    assert unchanged == child


def test_lists_contain_only_the_households_own_children(
    bclient: TestClient, households: tuple[Session, Session]
) -> None:
    a, b = households
    mine = {create_child(bclient, a, display_name=f"A{n}").json()["id"] for n in range(3)}
    theirs = {create_child(bclient, b, display_name="B0").json()["id"]}
    listed_a = {
        c["id"] for c in bclient.get(f"{API}/children", headers=a.headers()).json()["items"]
    }
    listed_b = {
        c["id"] for c in bclient.get(f"{API}/children", headers=b.headers()).json()["items"]
    }
    assert listed_a == mine
    assert listed_b == theirs


def test_idempotency_keys_are_scoped_to_the_household(
    bclient: TestClient, households: tuple[Session, Session]
) -> None:
    a, b = households
    key = str(uuid.uuid4())
    first = create_child(bclient, a, key=key, display_name="Same")
    second = create_child(bclient, b, key=key, display_name="Same")
    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["id"] != second.json()["id"]
    assert "Idempotent-Replayed" not in second.headers


def test_a_cursor_from_another_household_reveals_nothing(
    bclient: TestClient, households: tuple[Session, Session]
) -> None:
    a, b = households
    for n in range(3):
        create_child(bclient, a, display_name=f"A{n}")
    cursor = bclient.get(f"{API}/children", params={"limit": 1}, headers=a.headers()).json()[
        "next_cursor"
    ]
    assert cursor
    page = bclient.get(f"{API}/children", params={"cursor": cursor}, headers=b.headers())
    assert page.status_code in (200, 422)
    if page.status_code == 200:
        assert page.json()["items"] == []


def test_administrators_cannot_read_household_data(
    business_app: Any, bclient: TestClient, households: tuple[Session, Session]
) -> None:
    a, _ = households
    child = create_child(bclient, a).json()
    admin = sign_in(business_app, "admin@example.com", "Correct-Horse-9-Battery")
    for path in ("/children", f"/children/{child['id']}"):
        r = bclient.get(f"{API}{path}", headers=admin.headers())
        assert r.status_code == 403
        assert child["display_name"] not in r.text
