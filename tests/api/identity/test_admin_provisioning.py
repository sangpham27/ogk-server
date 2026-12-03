"""Admin provisioning against contracts/openapi.yaml (tasks T058; FR-010; R-31)."""

from __future__ import annotations

import uuid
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
    login_http,
    provision_parent,
    session_from,
    sign_in,
)

pytestmark = [pytest.mark.api, pytest.mark.security]


@pytest.fixture
def admin(business_app: Any, bclient: TestClient) -> Session:
    account = bootstrap_admin(business_app)
    return sign_in(business_app, account.email, account.password)


def provision(client: TestClient, admin: Session, email: str, **headers: str) -> Any:
    return client.post(
        f"{API}/admin/parents",
        json={"email": email, "display_name": "Sam"},
        headers={**admin.headers(), **headers},
    )


@pytest.mark.req("FR-010")
def test_provisioning_returns_the_temporary_password_once(
    bclient: TestClient, admin: Session, contract: Any
) -> None:
    r = provision(bclient, admin, "sam@example.com")
    body = contract.assert_matches(r, "ParentProvisioned", status=201)
    assert body["email"] == "sam@example.com"
    assert body["display_name"] == "Sam"
    assert body["status"] == "ACTIVE"
    assert body["must_change_password"] is True
    assert body["locked_until"] is None
    assert body["temporary_password_expires_at"] == "2026-12-02T08:00:00.000Z"  # 72 h
    assert len(body["temporary_password"]) == 16
    listed = bclient.get(f"{API}/admin/parents", headers=admin.headers()).json()["items"]
    assert all("temporary_password" not in item for item in listed)


@pytest.mark.req("FR-010")
def test_the_temporary_password_is_stored_only_as_an_argon2id_hash(
    business_app: Any, bclient: TestClient, admin: Session
) -> None:
    body = provision(bclient, admin, "sam@example.com").json()
    engine = business_app.state.container.engine
    with engine.connect() as conn:
        stored = conn.execute(
            text("SELECT password_hash FROM users WHERE id = :id"), {"id": body["id"]}
        ).scalar_one()
    assert stored.startswith("$argon2id$")
    assert body["temporary_password"] not in stored


@pytest.mark.req("FR-010")
def test_a_duplicate_email_is_a_conflict(
    bclient: TestClient, admin: Session, contract: Any
) -> None:
    assert provision(bclient, admin, "sam@example.com").status_code == 201
    contract.assert_error(
        provision(bclient, admin, " SAM@example.com"), 409, "EMAIL_ALREADY_EXISTS"
    )
    contract.assert_error(
        provision(bclient, admin, "admin@example.com"), 409, "EMAIL_ALREADY_EXISTS"
    )


@pytest.mark.req("FR-010")
def test_us1_2_a_refused_duplicate_leaves_exactly_one_account(
    business_app: Any, bclient: TestClient, admin: Session
) -> None:
    """US1.2: provisioning an existing email again creates no second account (T271, F6)."""

    def accounts() -> int:
        with business_app.state.container.engine.connect() as conn:
            return int(conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one())

    assert provision(bclient, admin, "sam@example.com").status_code == 201
    before = accounts()
    for variant in ("sam@example.com", " SAM@example.com", "Sam@Example.COM "):
        assert provision(bclient, admin, variant).status_code == 409
    assert accounts() == before
    listed = bclient.get(f"{API}/admin/parents", headers=admin.headers()).json()["items"]
    assert [item["email"] for item in listed] == ["sam@example.com"]


@pytest.mark.req("FR-010")
def test_idempotency_key_is_not_honored(bclient: TestClient, admin: Session, contract: Any) -> None:
    key = str(uuid.uuid4())
    first = provision(bclient, admin, "sam@example.com", **{"Idempotency-Key": key})
    assert first.status_code == 201
    assert "Idempotent-Replayed" not in first.headers
    replay = provision(bclient, admin, "sam@example.com", **{"Idempotency-Key": key})
    contract.assert_error(replay, 409, "EMAIL_ALREADY_EXISTS")
    assert first.json()["temporary_password"] not in replay.text


@pytest.mark.req("FR-010")
@pytest.mark.parametrize(
    "body",
    [
        {"email": "sam@example.com"},
        {"display_name": "Sam"},
        {"email": "not-an-email", "display_name": "Sam"},
        {"email": "sam@example.com", "display_name": ""},
        {"email": "sam@example.com", "display_name": "Sam", "password": "Chosen-By-Admin-1"},
        {"email": "sam@example.com", "display_name": "Sam", "role": "ADMIN"},
    ],
)
def test_invalid_provisioning_requests_are_rejected(
    bclient: TestClient, admin: Session, contract: Any, body: dict[str, Any]
) -> None:
    r = bclient.post(f"{API}/admin/parents", json=body, headers=admin.headers())
    contract.assert_error(r, 422, "VALIDATION_FAILED")


@pytest.mark.req("FR-010")
def test_the_list_returns_account_metadata_only(
    business_app: Any, bclient: TestClient, admin: Session, contract: Any
) -> None:
    parent = active_parent(business_app, bclient, admin, "sam@example.com")
    session = sign_in(business_app, parent.email, parent.password)
    bclient.post(
        f"{API}/children",
        json={"display_name": "Kid", "age_band": "UNDER_6", "time_zone": "UTC"},
        headers=session.headers(),
    )
    r = bclient.get(f"{API}/admin/parents", headers=admin.headers())
    page = contract.assert_matches(r, "ParentAccountPage", status=200)
    assert page["next_cursor"] is None
    [item] = page["items"]  # parents only, never the admin
    assert set(item) <= {
        "id",
        "email",
        "display_name",
        "status",
        "must_change_password",
        "locked_until",
        "created_at",
    }
    assert item["email"] == "sam@example.com"
    assert item["must_change_password"] is False
    assert "Kid" not in r.text


def test_the_list_is_paginated(bclient: TestClient, admin: Session, contract: Any) -> None:
    for n in range(5):
        provision_parent(bclient, admin, f"p{n}@example.com")
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = contract.assert_matches(
            bclient.get(f"{API}/admin/parents", params=params, headers=admin.headers()),
            "ParentAccountPage",
            status=200,
        )
        assert len(page["items"]) <= 2
        seen += [item["email"] for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == [f"p{n}@example.com" for n in range(5)]
    tampered = bclient.get(
        f"{API}/admin/parents", params={"cursor": "AAAA" + "x" * 30}, headers=admin.headers()
    )
    contract.assert_error(tampered, 422, "INVALID_CURSOR")


@pytest.mark.req("FR-010")
def test_a_temporary_password_reset_replaces_the_password_and_revokes_sessions(
    business_app: Any, bclient: TestClient, admin: Session, contract: Any, fake_clock: FakeClock
) -> None:
    parent = active_parent(business_app, bclient, admin, "sam@example.com")
    existing = sign_in(business_app, parent.email, parent.password)
    fake_clock.advance(minutes=25)  # within the admin session's 30-minute idle window
    r = bclient.post(
        f"{API}/admin/parents/{parent.user_id}/temporary-password", headers=admin.headers()
    )
    body = contract.assert_matches(r, "TemporaryPassword", status=200)
    assert body["expires_at"] == "2026-12-02T08:25:00.000Z"
    assert bclient.get(f"{API}/auth/session", headers=existing.headers()).status_code == 401
    assert login_http(bclient, parent.email, PASSWORD).status_code == 401
    fresh = session_from(login_http(bclient, parent.email, body["temporary_password"]))
    gated = bclient.get(f"{API}/children", headers=fresh.headers())
    contract.assert_error(gated, 403, "PASSWORD_CHANGE_REQUIRED")


@pytest.mark.req("FR-010")
def test_a_temporary_password_reset_ends_a_lock_at_once(
    business_app: Any, bclient: TestClient, admin: Session
) -> None:
    """R-09 lockout recovery: an admin reset clears the lock without the 15-minute wait (F4)."""
    parent = active_parent(business_app, bclient, admin, "sam@example.com")
    for _ in range(5):
        assert login_http(bclient, parent.email, "Not-The-Password-1").status_code == 401
    assert login_http(bclient, parent.email, PASSWORD).status_code == 401  # locked
    r = bclient.post(
        f"{API}/admin/parents/{parent.user_id}/temporary-password", headers=admin.headers()
    )
    assert r.status_code == 200
    signed_in = login_http(bclient, parent.email, r.json()["temporary_password"])
    assert signed_in.status_code == 200
    with business_app.state.container.engine.connect() as conn:
        row = conn.execute(
            text("SELECT failed_login_count, locked_until FROM users WHERE id = :id"),
            {"id": str(parent.user_id)},
        ).one()
    assert tuple(row) == (0, None)


def test_resetting_an_unknown_or_admin_account_is_not_found(
    bclient: TestClient, admin: Session, contract: Any
) -> None:
    for target in (uuid.uuid4(), admin.user_id):
        r = bclient.post(
            f"{API}/admin/parents/{target}/temporary-password", headers=admin.headers()
        )
        contract.assert_error(r, 404, "NOT_FOUND")


@pytest.mark.req("FR-010")
def test_an_expired_temporary_password_no_longer_signs_in(
    bclient: TestClient, admin: Session, contract: Any, fake_clock: FakeClock
) -> None:
    _, temporary = provision_parent(bclient, admin, "sam@example.com")
    fake_clock.advance(minutes=4320)
    contract.assert_error(
        login_http(bclient, "sam@example.com", temporary), 401, "INVALID_CREDENTIALS"
    )


@pytest.mark.req("FR-010")
def test_provisioning_writes_an_admin_audit_record_without_personal_data(
    business_app: Any, bclient: TestClient, admin: Session
) -> None:
    body = provision(bclient, admin, "sam@example.com").json()
    bclient.post(f"{API}/admin/parents/{body['id']}/temporary-password", headers=admin.headers())
    engine = business_app.state.container.engine
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT actor_user_id, action, target_type, target_id, source_ip_enc, "
                "previous_value, new_value FROM admin_audit_records ORDER BY occurred_at, action"
            )
        ).all()
    assert [r.action for r in rows] == ["PARENT_PROVISIONED", "TEMP_PASSWORD_RESET"]
    for row in rows:
        assert row.actor_user_id == str(admin.user_id)
        assert (row.target_type, row.target_id) == ("PARENT_ACCOUNT", body["id"])
        assert row.source_ip_enc is not None
        stored = f"{row.previous_value} {row.new_value}"
        assert "sam@example.com" not in stored
        assert "Sam" not in stored
        assert body["temporary_password"] not in stored
