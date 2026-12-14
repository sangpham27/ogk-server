"""Quickstart Q1 and Q2 as user journeys (tasks T056, T265).

Scenarios (spec numbering 1 - 22): US1.1, US1.3, US1.5, US1.7, US1.9 - US1.12, US1.14 - US1.16,
US1.19, US1.20.

Endpoint details live in the contract tests; these tests follow what people do.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from ogk.platform.clock import FakeClock
from tests._support.accounts import (
    API,
    PASSWORD,
    Session,
    bootstrap_admin,
    change_password,
    create_child,
    login_http,
    provision_parent,
    session_from,
)

pytestmark = pytest.mark.req(
    "FR-076",
    "FR-001",
    "FR-002",
    "FR-003",
    "FR-005",
    "FR-006",
    "FR-007",
    "FR-009",
    "FR-010",
    "FR-012",
    "FR-013",
    "SC-001",
)


def sign_in_over_http(client: TestClient, email: str, password: str) -> Session:
    return session_from(login_http(client, email, password))


def test_q1_provisioning_first_sign_in_and_isolated_households(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock
) -> None:
    admin_account = bootstrap_admin(business_app)
    admin = sign_in_over_http(bclient, admin_account.email, admin_account.password)

    # US1.1: the admin provisions two parents; there is no self-registration.
    _, temp_a = provision_parent(bclient, admin, "alex@example.com", "Alex")
    _, temp_b = provision_parent(bclient, admin, "bo@example.com", "Bo")
    assert bclient.post(
        f"{API}/parents", json={"email": "self@example.com", "password": PASSWORD}
    ).status_code in (404, 405)

    # US1.3: with the temporary password only the password can be changed.
    alex = sign_in_over_http(bclient, "alex@example.com", temp_a)
    gated = create_child(bclient, alex)
    assert (gated.status_code, gated.json()["error"]["code"]) == (403, "PASSWORD_CHANGE_REQUIRED")
    # US1.5: a short password is refused.
    assert change_password(bclient, alex, temp_a, "short-pw").status_code == 422
    assert change_password(bclient, alex, temp_a, PASSWORD).status_code == 204

    bo = sign_in_over_http(bclient, "bo@example.com", temp_b)
    assert change_password(bclient, bo, temp_b, PASSWORD + "-bo").status_code == 204

    # US1.15: the child belongs to Alex and is listed for Alex only.
    child = create_child(bclient, alex, display_name="Mika", age_band="AGE_12_14").json()
    listed = bclient.get(f"{API}/children", headers=alex.headers()).json()["items"]
    assert [c["id"] for c in listed] == [child["id"]]
    assert bclient.get(f"{API}/children", headers=bo.headers()).json()["items"] == []

    # US1.19: Bo can neither see nor change it, and learns nothing about it.
    for method, body in (("GET", None), ("PATCH", {"display_name": "Bo's", "version": 1})):
        r = bclient.request(
            method, f"{API}/children/{child['id']}", json=body, headers=bo.headers()
        )
        assert r.status_code == 404
        assert "Mika" not in r.text

    # US1.16: data beyond the minimal profile is refused.
    r = bclient.post(
        f"{API}/children",
        json={
            "display_name": "Noa",
            "age_band": "UNDER_6",
            "time_zone": "UTC",
            "birth_date": "2021-02-03",
        },
        headers=alex.headers(),
    )
    assert r.status_code == 422

    # US1.14: without the anti-forgery token nothing changes.
    r = bclient.patch(
        f"{API}/children/{child['id']}",
        json={"display_name": "Forged", "version": 1},
        headers=alex.headers(csrf=False),
    )
    assert r.status_code == 403
    assert (
        bclient.get(f"{API}/children/{child['id']}", headers=alex.headers()).json()["display_name"]
        == "Mika"
    )

    # US1.20: the admin sees account metadata, never the household's children.
    accounts = bclient.get(f"{API}/admin/parents", headers=admin.headers())
    assert accounts.status_code == 200
    assert "Mika" not in accounts.text
    assert bclient.get(f"{API}/children", headers=admin.headers()).status_code == 403

    # US1.12: logout ends the session at once.
    assert bclient.post(f"{API}/auth/logout", headers=bo.headers()).status_code == 204
    assert bclient.get(f"{API}/children", headers=bo.headers()).status_code == 401
    # US1.7: a session unused for more than 30 minutes ends (the 12-hour cap for an active
    # session is covered in tests/security/test_sessions.py).
    fake_clock.advance(minutes=31)
    expired = bclient.get(f"{API}/children", headers=alex.headers())
    assert (expired.status_code, expired.json()["error"]["code"]) == (401, "SESSION_EXPIRED")


def test_q2_lockout_after_five_failures(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock
) -> None:
    admin_account = bootstrap_admin(business_app)
    admin = sign_in_over_http(bclient, admin_account.email, admin_account.password)
    _, temporary = provision_parent(bclient, admin, "alex@example.com", "Alex")
    first = sign_in_over_http(bclient, "alex@example.com", temporary)
    assert change_password(bclient, first, temporary, PASSWORD).status_code == 204

    for _ in range(5):
        assert login_http(bclient, "alex@example.com", "Not-The-Password-1").status_code == 401
    # US1.9, US1.10: the sixth attempt is refused even with the correct password, for 15
    # minutes, with the same response as a wrong password (T258).
    sixth = login_http(bclient, "alex@example.com", PASSWORD)
    unknown = login_http(bclient, "nobody@example.com", PASSWORD)
    assert (sixth.status_code, sixth.json()["error"]["code"]) == (401, "INVALID_CREDENTIALS")
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (401, "INVALID_CREDENTIALS")
    assert "Retry-After" not in sixth.headers
    fake_clock.advance(minutes=10)
    assert login_http(bclient, "alex@example.com", PASSWORD).status_code == 401
    fake_clock.advance(minutes=5)
    assert login_http(bclient, "alex@example.com", PASSWORD).status_code == 200

    # US1.9: the counter was reset, so four new failures do not lock the account again.
    for _ in range(4):
        assert login_http(bclient, "alex@example.com", "Not-The-Password-1").status_code == 401
    assert login_http(bclient, "alex@example.com", PASSWORD).status_code == 200

    with business_app.state.container.engine.connect() as conn:
        kinds = conn.execute(text("SELECT type FROM security_events")).scalars().all()
    assert kinds.count("LOGIN_FAILED") == 12
    assert kinds.count("ACCOUNT_LOCKED") == 1


@pytest.mark.req("FR-004")
def test_us1_11_many_failures_from_one_address_are_throttled(
    business_app: Any, bclient: TestClient
) -> None:
    bootstrap_admin(business_app)
    codes = [
        login_http(bclient, f"guess{n}@example.com", "Guess-Password-1").status_code
        for n in range(25)
    ]
    assert codes[:20] == [401] * 20
    assert codes[20:] == [429] * 5
