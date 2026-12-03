"""Auth endpoints against contracts/openapi.yaml (tasks T057; FR-001, FR-003 - FR-007)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import (
    API,
    NEW_PASSWORD,
    PASSWORD,
    Session,
    active_parent,
    bootstrap_admin,
    change_password,
    login_http,
    sign_in,
)

pytestmark = [pytest.mark.api, pytest.mark.security]
EMAIL = "parent@example.com"


@pytest.fixture
def admin(business_app: Any, bclient: TestClient) -> Session:
    account = bootstrap_admin(business_app)
    return sign_in(business_app, account.email, account.password)


@pytest.fixture
def parent(business_app: Any, bclient: TestClient, admin: Session) -> Session:
    account = active_parent(business_app, bclient, admin, EMAIL)
    return sign_in(business_app, account.email, account.password)


# --------------------------------------------------------------------- login
@pytest.mark.req("FR-001", "FR-005")
def test_login_returns_session_info_and_a_hardened_cookie(
    bclient: TestClient, parent: Session, contract: Any, fake_clock: FakeClock
) -> None:
    r = bclient.post(f"{API}/auth/login", json={"email": EMAIL, "password": PASSWORD})
    body = contract.assert_matches(r, "SessionInfo", status=200)
    assert body["role"] == "PARENT"
    assert body["must_change_password"] is False
    assert body["user_id"] == str(parent.user_id)
    assert body["expires_at"] == "2026-11-29T20:00:00.000Z"  # 12 h absolute
    assert body["csrf_token"]
    cookie = r.headers["set-cookie"]
    name_value, *attributes = (part.strip() for part in cookie.split(";"))
    assert name_value.startswith("ogk_session=")
    assert len(name_value) > len("ogk_session=") + 40
    lowered = {a.lower() for a in attributes}
    assert {"httponly", "secure", "samesite=lax", "path=/api"} <= lowered
    assert "max-age=43200" in lowered
    assert body["csrf_token"] not in cookie


@pytest.mark.req("FR-001")
def test_login_works_with_a_differently_cased_email(bclient: TestClient, parent: Session) -> None:
    assert login_http(bclient, "  PARENT@Example.com ", PASSWORD).status_code == 200


@pytest.mark.req("FR-001")
@pytest.mark.parametrize(
    ("email", "password"),
    [(EMAIL, "Wrong-Password-1"), ("nobody@example.com", PASSWORD)],
    ids=["wrong-password", "unknown-email"],
)
def test_bad_credentials_are_indistinguishable(
    bclient: TestClient, parent: Session, contract: Any, email: str, password: str
) -> None:
    r = login_http(bclient, email, password)
    error = contract.assert_error(r, 401, "INVALID_CREDENTIALS")
    assert error["message"] == "The e-mail address or password is incorrect."
    assert "set-cookie" not in r.headers


@pytest.mark.req("FR-003")
def test_the_sixth_attempt_after_five_failures_is_refused_as_invalid_credentials(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    # T258 (Session 2026-11-30): a locked account has no distinct response; 423 is gone.
    for _ in range(5):
        contract.assert_error(
            login_http(bclient, EMAIL, "Wrong-Password-1"), 401, "INVALID_CREDENTIALS"
        )
    r = login_http(bclient, EMAIL, PASSWORD)
    error = contract.assert_error(r, 401, "INVALID_CREDENTIALS")
    assert error["message"] == "The e-mail address or password is incorrect."
    assert "retry-after" not in r.headers
    assert "set-cookie" not in r.headers


@pytest.mark.req("FR-003")
def test_the_lock_ends_after_fifteen_minutes(
    bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    for _ in range(5):
        login_http(bclient, EMAIL, "Wrong-Password-1")
    fake_clock.advance(minutes=14, seconds=59)
    assert login_http(bclient, EMAIL, PASSWORD).status_code == 401
    fake_clock.advance(seconds=1)
    assert login_http(bclient, EMAIL, PASSWORD).status_code == 200


# Headers that legitimately differ between any two responses.
_PER_RESPONSE_HEADERS = {"date", "x-request-id"}


def _observable(response: Any) -> tuple[int, Any, dict[str, str]]:
    headers = {
        name: value
        for name, value in response.headers.items()
        if name.lower() not in _PER_RESPONSE_HEADERS
    }
    body = response.json()
    body["error"].pop("request_id", None)  # unique per response
    return response.status_code, body, headers


@pytest.mark.req("FR-003")
def test_locked_wrong_password_and_unknown_email_look_identical(
    bclient: TestClient, parent: Session, admin: Session
) -> None:
    """US1.10: an observer cannot tell a locked account from one that does not exist."""
    wrong = login_http(bclient, "admin@example.com", "Wrong-Password-1")
    unknown = login_http(bclient, "nobody@example.com", "Wrong-Password-1")
    for _ in range(5):
        login_http(bclient, EMAIL, "Wrong-Password-1")
    locked = login_http(bclient, EMAIL, PASSWORD)
    assert _observable(locked) == _observable(wrong) == _observable(unknown)
    assert locked.status_code == 401


@pytest.mark.req("FR-004")
def test_login_is_rate_limited_per_address(
    bclient: TestClient, parent: Session, contract: Any, fake_clock: FakeClock
) -> None:
    for n in range(20):
        r = login_http(bclient, f"user{n}@example.com", "Wrong-Password-1")
        assert r.status_code == 401
    r = login_http(bclient, EMAIL, PASSWORD)
    contract.assert_error(r, 429, "RATE_LIMITED")
    assert 1 <= int(r.headers["Retry-After"]) <= 900
    fake_clock.advance(minutes=15)
    assert login_http(bclient, EMAIL, PASSWORD).status_code == 200


@pytest.mark.req("FR-004")
def test_us1_11_successful_sign_ins_count_toward_the_address_limit(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    """US1.11: 20 attempts "successful or not" fill the per-address window (T271, F2)."""
    for _ in range(20):
        assert login_http(bclient, EMAIL, PASSWORD).status_code == 200
    contract.assert_error(login_http(bclient, EMAIL, PASSWORD), 429, "RATE_LIMITED")


def _without_client_address(app: Any) -> Any:
    """The application as reached by a request whose peer address is unknown."""

    async def asgi(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await app(scope, receive, send)

    return asgi


@pytest.mark.req("FR-004")
def test_requests_without_a_client_ip_share_one_rate_limit_bucket(
    business_app: Any, bclient: TestClient, parent: Session, contract: Any
) -> None:
    """R-09: having no address never escapes the limit; all such requests share one counter."""
    no_ip = TestClient(_without_client_address(business_app), base_url="https://testserver")
    for n in range(20):
        assert login_http(no_ip, f"user{n}@example.com", "Wrong-Password-1").status_code == 401
    contract.assert_error(login_http(no_ip, EMAIL, PASSWORD), 429, "RATE_LIMITED")
    # A request that has an address is counted separately.
    assert login_http(bclient, EMAIL, PASSWORD).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"email": EMAIL},
        {"email": EMAIL, "password": ""},
        {"email": EMAIL, "password": "x" * 129},
        {"email": EMAIL, "password": PASSWORD, "remember": True},
    ],
)
def test_malformed_login_requests_fail_validation(
    bclient: TestClient, contract: Any, body: dict[str, Any]
) -> None:
    r = bclient.post(f"{API}/auth/login", json=body)
    error = contract.assert_error(r, 422, "VALIDATION_FAILED")
    assert PASSWORD not in r.text
    assert all("field" in d and "issue" in d for d in error["details"])


# --------------------------------------------------------------------- session and logout
@pytest.mark.req("FR-006")
def test_logout_revokes_the_session_on_the_server(bclient: TestClient, parent: Session) -> None:
    r = bclient.post(f"{API}/auth/logout", headers=parent.headers())
    assert r.status_code == 204
    cleared = r.headers["set-cookie"].lower()
    assert cleared.startswith("ogk_session=")
    assert "max-age=0" in cleared
    assert "path=/api" in cleared
    assert bclient.get(f"{API}/auth/session", headers=parent.headers()).status_code == 401


@pytest.mark.req("FR-007")
def test_logout_without_the_csrf_token_is_refused(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    contract.assert_error(
        bclient.post(f"{API}/auth/logout", headers=parent.headers(csrf=False)), 403, "CSRF_FAILED"
    )
    assert bclient.get(f"{API}/auth/session", headers=parent.headers()).status_code == 200


def test_get_session_reissues_the_csrf_token(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    r = bclient.get(f"{API}/auth/session", headers=parent.headers(csrf=False))
    body = contract.assert_matches(r, "SessionInfo", status=200)
    assert body["user_id"] == str(parent.user_id)
    assert body["csrf_token"] != parent.csrf_token
    renewed = Session(parent.user_id, parent.token, body["csrf_token"])
    # The new token protects unsafe requests; the old one no longer does.
    assert bclient.post(f"{API}/auth/logout", headers=parent.headers()).status_code == 403
    assert bclient.post(f"{API}/auth/logout", headers=renewed.headers()).status_code == 204


@pytest.mark.parametrize("path", ["/auth/session", "/parents/me"])
def test_requests_without_a_session_are_unauthenticated(
    bclient: TestClient, contract: Any, path: str
) -> None:
    contract.assert_error(bclient.get(f"{API}{path}"), 401, "UNAUTHENTICATED")
    contract.assert_error(
        bclient.get(f"{API}{path}", headers={"Cookie": "ogk_session=forged"}),
        401,
        "UNAUTHENTICATED",
    )


def test_a_session_token_is_not_accepted_as_a_bearer_token(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    r = bclient.get(f"{API}/auth/session", headers={"Authorization": f"Bearer {parent.token}"})
    contract.assert_error(r, 401, "UNAUTHENTICATED")


# --------------------------------------------------------------------- password change
@pytest.mark.req("FR-002")
def test_password_change_rules(bclient: TestClient, parent: Session, contract: Any) -> None:
    short = change_password(bclient, parent, PASSWORD, "too-short")
    contract.assert_error(short, 422, "VALIDATION_FAILED")
    same = change_password(bclient, parent, PASSWORD, PASSWORD)
    assert contract.assert_error(same, 422, "VALIDATION_FAILED")["details"] == [
        {"field": "new_password", "issue": "PASSWORD_UNCHANGED"}
    ]
    as_email = change_password(bclient, parent, PASSWORD, EMAIL)
    assert contract.assert_error(as_email, 422, "VALIDATION_FAILED")["details"] == [
        {"field": "new_password", "issue": "PASSWORD_EQUALS_EMAIL"}
    ]
    wrong = change_password(bclient, parent, "Wrong-Password-1", NEW_PASSWORD)
    contract.assert_error(wrong, 401, "INVALID_CREDENTIALS")
    assert login_http(bclient, EMAIL, PASSWORD).status_code == 200


@pytest.mark.req("FR-006a")
def test_password_change_keeps_this_session_and_revokes_the_others(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    other = sign_in(business_app, EMAIL, PASSWORD)
    assert change_password(bclient, parent, PASSWORD, NEW_PASSWORD).status_code == 204
    assert bclient.get(f"{API}/auth/session", headers=parent.headers()).status_code == 200
    assert bclient.get(f"{API}/auth/session", headers=other.headers()).status_code == 401
    assert login_http(bclient, EMAIL, PASSWORD).status_code == 401
    assert login_http(bclient, EMAIL, NEW_PASSWORD).status_code == 200


@pytest.mark.req("FR-007")
def test_password_change_without_the_csrf_token_changes_nothing(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    r = bclient.post(
        f"{API}/auth/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=parent.headers(csrf=False),
    )
    contract.assert_error(r, 403, "CSRF_FAILED")
    assert login_http(bclient, EMAIL, PASSWORD).status_code == 200


# --------------------------------------------------------------------- own profile
def test_parents_can_read_and_rename_their_own_profile(
    bclient: TestClient, parent: Session, contract: Any
) -> None:
    me = contract.assert_matches(
        bclient.get(f"{API}/parents/me", headers=parent.headers()), "ParentProfile", status=200
    )
    assert me == {"id": str(parent.user_id), "email": EMAIL, "display_name": "Parent"}
    r = bclient.patch(f"{API}/parents/me", json={"display_name": "Robin"}, headers=parent.headers())
    assert contract.assert_matches(r, "ParentProfile", status=200)["display_name"] == "Robin"
    bad = bclient.patch(f"{API}/parents/me", json={"display_name": ""}, headers=parent.headers())
    contract.assert_error(bad, 422, "VALIDATION_FAILED")


def test_admins_have_no_parent_profile(bclient: TestClient, admin: Session, contract: Any) -> None:
    contract.assert_error(
        bclient.get(f"{API}/parents/me", headers=admin.headers()), 403, "ROLE_NOT_PERMITTED"
    )


def test_expiry_is_absolute_even_for_an_active_user(
    bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    # Requests every 25 minutes keep the session clear of the idle timeout (T262).
    for _ in range(28):  # 11 h 40 min
        fake_clock.advance(minutes=25)
        assert bclient.get(f"{API}/auth/session", headers=parent.headers()).status_code == 200
    fake_clock.advance(minutes=19)
    assert bclient.get(f"{API}/auth/session", headers=parent.headers()).status_code == 200
    fake_clock.advance(minutes=1)
    assert bclient.get(f"{API}/auth/session", headers=parent.headers()).status_code == 401
    assert fake_clock.now() == dt.datetime(2026, 11, 29, 20, 0, tzinfo=dt.UTC)
