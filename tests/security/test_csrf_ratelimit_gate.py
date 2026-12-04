"""CSRF, the per-address login limit, and the temporary-password gate (tasks T063).

FR-004, FR-007, FR-010; R-08, R-09.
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
    active_parent,
    bootstrap_admin,
    change_password,
    login_http,
    provision_parent,
    session_from,
    sign_in,
)

pytestmark = pytest.mark.security


@pytest.fixture
def admin(business_app: Any, bclient: TestClient) -> Session:
    account = bootstrap_admin(business_app)
    return sign_in(business_app, account.email, account.password)


@pytest.fixture
def parent(business_app: Any, bclient: TestClient, admin: Session) -> Session:
    account = active_parent(business_app, bclient, admin, "parent@example.com")
    return sign_in(business_app, account.email, account.password)


CHILD = {"display_name": "Kid", "age_band": "AGE_6_11", "time_zone": "UTC"}


# --------------------------------------------------------------------- CSRF (FR-007)
@pytest.mark.req("FR-007")
@pytest.mark.parametrize("token", [None, "", "guess", "x" * 43])
def test_state_changes_without_the_sessions_csrf_token_change_nothing(
    bclient: TestClient, parent: Session, contract: Any, token: str | None
) -> None:
    headers = parent.headers(csrf=False)
    if token is not None:
        headers["X-CSRF-Token"] = token
    r = bclient.post(f"{API}/children", json=CHILD, headers=headers)
    contract.assert_error(r, 403, "CSRF_FAILED")
    assert bclient.get(f"{API}/children", headers=parent.headers()).json()["items"] == []


@pytest.mark.req("FR-007")
def test_another_sessions_csrf_token_is_refused(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    other = sign_in(business_app, "parent@example.com", PASSWORD)
    headers = {**parent.headers(csrf=False), "X-CSRF-Token": other.csrf_token}
    assert bclient.post(f"{API}/children", json=CHILD, headers=headers).status_code == 403


@pytest.mark.req("FR-007")
def test_admin_state_changes_need_the_csrf_token_too(
    bclient: TestClient, admin: Session, contract: Any
) -> None:
    r = bclient.post(
        f"{API}/admin/parents",
        json={"email": "x@example.com", "display_name": "X"},
        headers=admin.headers(csrf=False),
    )
    contract.assert_error(r, 403, "CSRF_FAILED")
    assert bclient.get(f"{API}/admin/parents", headers=admin.headers()).json()["items"] == []


@pytest.mark.req("FR-007")
def test_safe_methods_need_no_csrf_token(bclient: TestClient, parent: Session) -> None:
    assert bclient.get(f"{API}/children", headers=parent.headers(csrf=False)).status_code == 200


# --------------------------------------------------------------------- rate limit (FR-004)
@pytest.mark.req("FR-004")
def test_more_than_twenty_logins_per_fifteen_minutes_from_one_address_are_refused(
    business_app: Any, bclient: TestClient, parent: Session, contract: Any, fake_clock: FakeClock
) -> None:
    for n in range(20):
        assert login_http(bclient, f"a{n}@example.com", "Wrong-Password-1").status_code == 401
        fake_clock.advance(seconds=30)
    refused = login_http(bclient, "parent@example.com", PASSWORD)
    contract.assert_error(refused, 429, "RATE_LIMITED")
    # 20 attempts over 600 s: the oldest leaves the window 300 s from now.
    assert refused.headers["Retry-After"] == "300"
    with business_app.state.container.engine.connect() as conn:
        kinds = conn.execute(text("SELECT type FROM security_events")).scalars().all()
    assert "RATE_LIMITED" in kinds
    fake_clock.advance(seconds=300)
    assert login_http(bclient, "parent@example.com", PASSWORD).status_code == 200


@pytest.mark.req("FR-004")
def test_the_limit_is_per_address_not_per_account(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    for n in range(20):
        login_http(bclient, f"a{n}@example.com", "Wrong-Password-1")
    assert login_http(bclient, "parent@example.com", PASSWORD).status_code == 429
    # Another address is unaffected.
    assert sign_in(business_app, "parent@example.com", PASSWORD).token


@pytest.mark.req("FR-004", "FR-003")
def test_a_refused_attempt_does_not_count_towards_the_account_lockout(
    bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    for n in range(20):
        login_http(bclient, f"a{n}@example.com", "Wrong-Password-1")
    for _ in range(10):
        assert login_http(bclient, "parent@example.com", "Wrong-Password-1").status_code == 429
    fake_clock.advance(minutes=15)
    # Ten refused wrong passwords never reached the account, so it is not locked.
    assert login_http(bclient, "parent@example.com", PASSWORD).status_code == 200


# --------------------------------------------------------------------- temporary password gate
@pytest.mark.req("FR-010")
def test_a_temporary_password_session_may_only_change_the_password(
    bclient: TestClient, admin: Session, contract: Any
) -> None:
    _, temporary = provision_parent(bclient, admin, "new@example.com")
    r = login_http(bclient, "new@example.com", temporary)
    assert r.json()["must_change_password"] is True
    first = session_from(r)
    for method, path, body in (
        ("GET", "/children", None),
        ("POST", "/children", CHILD),
        ("GET", "/parents/me", None),
        ("PATCH", "/parents/me", {"display_name": "N"}),
    ):
        refused = bclient.request(method, f"{API}{path}", json=body, headers=first.headers())
        contract.assert_error(refused, 403, "PASSWORD_CHANGE_REQUIRED")
    session = bclient.get(f"{API}/auth/session", headers=first.headers())
    assert session.json()["must_change_password"] is True
    first = Session(first.user_id, first.token, session.json()["csrf_token"])  # re-issued
    assert change_password(bclient, first, temporary, PASSWORD).status_code == 204
    assert bclient.get(f"{API}/children", headers=first.headers()).status_code == 200
    assert (
        bclient.get(f"{API}/auth/session", headers=first.headers()).json()["must_change_password"]
        is False
    )


@pytest.mark.req("FR-010")
def test_a_temporary_password_session_may_sign_out(bclient: TestClient, admin: Session) -> None:
    _, temporary = provision_parent(bclient, admin, "new@example.com")
    first = session_from(login_http(bclient, "new@example.com", temporary))
    assert bclient.post(f"{API}/auth/logout", headers=first.headers()).status_code == 204


@pytest.mark.req("FR-008")
def test_parents_cannot_use_admin_routes(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    contract.assert_error(
        bclient.get(f"{API}/admin/parents", headers=parent.headers()), 403, "ROLE_NOT_PERMITTED"
    )
    r = bclient.post(
        f"{API}/admin/parents",
        json={"email": "x@example.com", "display_name": "X"},
        headers=parent.headers(),
    )
    contract.assert_error(r, 403, "ROLE_NOT_PERMITTED")
