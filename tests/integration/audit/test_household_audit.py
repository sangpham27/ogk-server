"""Household audit of account and child-profile changes (T263; FR-073a, US1.21; R-14).

Each change a parent makes to their own account or to a child profile writes one
``household_audit_records`` row in the same transaction: actor, time, the trusted request IP
(encrypted), the action, and the previous and new values. Personal and child-profile fields
(email, display names, age band, time zone) and secrets appear only as ``"[changed]"``, so no child
data outlives a child deletion in an audit record. The table is append-only.
"""

from __future__ import annotations

import itertools
import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ogk.platform.clock import FakeClock
from ogk.shared.domain.audit_context import AuditContext
from tests._support.accounts import (
    API,
    NEW_PASSWORD,
    PASSWORD,
    Account,
    Session,
    active_parent,
    bootstrap_admin,
    change_password,
    create_child,
    sign_in,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-073a")]

CHANGED = "[changed]"
IP_AAD = "household_audit_records.source_ip_enc"
CLIENT_IP = "testclient"  # the peer address the test client presents
EMAIL = "pat@example.com"
PERSONAL_TEXT = (EMAIL, "Pat", "Patricia", "Kiddo", "Kiddy", "AGE_6_11", "AGE_12_14", "Europe/")


# --------------------------------------------------------------------- fixtures and helpers
@pytest.fixture
def admin(business_app: Any, bclient: TestClient) -> Session:
    account = bootstrap_admin(business_app)
    return sign_in(business_app, account.email, account.password)


@pytest.fixture
def account(business_app: Any, bclient: TestClient, admin: Session) -> Account:
    # active_parent replaces the temporary password: that is already one audited change.
    return active_parent(business_app, bclient, admin, EMAIL, "Pat")


@pytest.fixture
def parent(business_app: Any, account: Account) -> Session:
    return sign_in(business_app, account.email, account.password)


def records(app: Any, parent_id: uuid.UUID) -> list[Any]:
    with app.state.container.engine.connect() as conn:
        return list(
            conn.execute(
                text("SELECT * FROM household_audit_records WHERE parent_id = :p ORDER BY seq"),
                {"p": str(parent_id)},
            ).all()
        )


def values(row: Any) -> tuple[Any, Any]:
    load = lambda raw: None if raw is None else json.loads(raw)  # noqa: E731
    return load(row.previous_value), load(row.new_value)


def source_ip(app: Any, row: Any) -> str:
    cipher = app.state.container.business.cipher
    return str(cipher.decrypt_str(row.source_ip_enc, aad=IP_AAD))


def assert_common(app: Any, row: Any, parent: Session, clock: FakeClock) -> None:
    assert row.parent_id == str(parent.user_id)
    assert row.actor_user_id == str(parent.user_id)
    assert row.occurred_at == clock.now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    assert source_ip(app, row) == CLIENT_IP


def recorder_context(app: Any) -> tuple[Any, Any]:
    return app.state.container.business.audit, app.state.container.uow


# --------------------------------------------------------------------- parent account
def test_a_password_change_is_audited_without_the_password(
    business_app: Any, bclient: TestClient, account: Account, parent: Session, fake_clock: FakeClock
) -> None:
    [first] = records(business_app, parent.user_id)  # the temporary password was replaced
    assert (first.action, first.target_type) == ("PASSWORD_CHANGED", "PARENT_ACCOUNT")
    assert values(first) == (
        {"password": CHANGED, "must_change_password": True},
        {"password": CHANGED, "must_change_password": False},
    )

    fake_clock.advance(minutes=5)
    assert change_password(bclient, parent, PASSWORD, NEW_PASSWORD).status_code == 204
    _, second = records(business_app, parent.user_id)
    assert (second.action, second.target_type) == ("PASSWORD_CHANGED", "PARENT_ACCOUNT")
    assert second.target_id == str(parent.user_id)
    assert values(second) == ({"password": CHANGED}, {"password": CHANGED})
    assert_common(business_app, second, parent, fake_clock)


def test_a_wrong_current_password_writes_no_audit_record(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    before = len(records(business_app, parent.user_id))
    r = change_password(bclient, parent, "Not-The-Password-1", NEW_PASSWORD)
    assert r.status_code != 204
    assert len(records(business_app, parent.user_id)) == before


def test_a_profile_update_records_the_name_only_as_changed(
    business_app: Any, bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    before = len(records(business_app, parent.user_id))
    fake_clock.advance(minutes=1)
    r = bclient.patch(
        f"{API}/parents/me", json={"display_name": "Patricia"}, headers=parent.headers()
    )
    assert r.status_code == 200
    rows = records(business_app, parent.user_id)
    assert len(rows) == before + 1
    row = rows[-1]
    assert (row.action, row.target_type, row.target_id) == (
        "PROFILE_UPDATED",
        "PARENT_ACCOUNT",
        str(parent.user_id),
    )
    assert values(row) == ({"display_name": CHANGED}, {"display_name": CHANGED})
    assert_common(business_app, row, parent, fake_clock)
    # Saving the same name again changes nothing, so nothing is audited.
    bclient.patch(f"{API}/parents/me", json={"display_name": "Patricia"}, headers=parent.headers())
    assert len(records(business_app, parent.user_id)) == before + 1


# --------------------------------------------------------------------- child profiles
def test_creating_a_child_is_audited_without_any_child_data(
    business_app: Any, bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    before = len(records(business_app, parent.user_id))
    fake_clock.advance(minutes=1)
    key = str(uuid.uuid4())
    created = create_child(bclient, parent, display_name="Kiddo", key=key)
    assert created.status_code == 201
    # An idempotent replay changes nothing and is not audited again.
    assert create_child(bclient, parent, display_name="Kiddo", key=key).status_code == 200
    rows = records(business_app, parent.user_id)
    assert len(rows) == before + 1
    row = rows[-1]
    assert (row.action, row.target_type, row.target_id) == (
        "CHILD_CREATED",
        "CHILD",
        created.json()["id"],
    )
    assert values(row) == (
        None,
        {"display_name": CHANGED, "age_band": CHANGED, "time_zone": CHANGED, "version": 1},
    )
    assert_common(business_app, row, parent, fake_clock)


def test_updating_a_child_records_only_which_fields_changed(
    business_app: Any, bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    child = create_child(bclient, parent, display_name="Kiddo").json()
    before = len(records(business_app, parent.user_id))
    fake_clock.advance(minutes=1)
    r = bclient.patch(
        f"{API}/children/{child['id']}",
        json={"age_band": "AGE_12_14", "time_zone": "Europe/Paris", "version": 1},
        headers=parent.headers(),
    )
    assert r.status_code == 200
    rows = records(business_app, parent.user_id)
    assert len(rows) == before + 1
    row = rows[-1]
    assert (row.action, row.target_type, row.target_id) == ("CHILD_UPDATED", "CHILD", child["id"])
    assert values(row) == (
        {"age_band": CHANGED, "time_zone": CHANGED, "version": 1},
        {"age_band": CHANGED, "time_zone": CHANGED, "version": 2},
    )
    assert_common(business_app, row, parent, fake_clock)

    # A stale version and an update that changes nothing write no record.
    stale = bclient.patch(
        f"{API}/children/{child['id']}",
        json={"display_name": "Kiddy", "version": 1},
        headers=parent.headers(),
    )
    assert stale.status_code == 409
    same = bclient.patch(
        f"{API}/children/{child['id']}",
        json={"age_band": "AGE_12_14", "version": 2},
        headers=parent.headers(),
    )
    assert same.status_code == 200
    assert len(records(business_app, parent.user_id)) == before + 1


def test_no_household_audit_record_contains_personal_or_child_data(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    child = create_child(bclient, parent, display_name="Kiddo").json()
    bclient.patch(
        f"{API}/children/{child['id']}",
        json={"display_name": "Kiddy", "age_band": "AGE_12_14", "version": 1},
        headers=parent.headers(),
    )
    bclient.patch(f"{API}/parents/me", json={"display_name": "Patricia"}, headers=parent.headers())
    change_password(bclient, parent, PASSWORD, NEW_PASSWORD)
    rows = records(business_app, parent.user_id)
    assert {r.action for r in rows} >= {
        "PASSWORD_CHANGED",
        "PROFILE_UPDATED",
        "CHILD_CREATED",
        "CHILD_UPDATED",
    }
    stored = " ".join(f"{r.previous_value} {r.new_value}" for r in rows)
    for secret in (*PERSONAL_TEXT, PASSWORD, NEW_PASSWORD):
        assert secret not in stored
    for row in rows:
        assert CLIENT_IP.encode() not in row.source_ip_enc  # encrypted at rest


# --------------------------------------------------------------------- atomicity and chain
def test_the_change_and_its_audit_record_commit_together(
    business_app: Any, bclient: TestClient, parent: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ogk.modules.audit.application.recorder import AuditRecorderService  # noqa: PLC0415

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(AuditRecorderService, "record_household_change", fail)
    with pytest.raises(RuntimeError):
        bclient.patch(
            f"{API}/parents/me", json={"display_name": "Patricia"}, headers=parent.headers()
        )
    monkeypatch.undo()
    profile = bclient.get(f"{API}/parents/me", headers=parent.headers()).json()
    assert profile["display_name"] == "Pat"  # rolled back with the failed audit write


def test_household_records_form_a_hash_chain_per_household(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    from ogk.modules.audit.public import verify_household_audit_chain  # noqa: PLC0415

    create_child(bclient, parent, display_name="Kiddo")
    bclient.patch(f"{API}/parents/me", json={"display_name": "Patricia"}, headers=parent.headers())
    rows = records(business_app, parent.user_id)
    assert [r.seq for r in rows] == list(range(1, len(rows) + 1))
    assert rows[0].prev_hash == bytes(32)
    for earlier, later in itertools.pairwise(rows):
        assert later.prev_hash == earlier.record_hash
    recorder, uow = recorder_context(business_app)
    assert uow.run(lambda u: verify_household_audit_chain(u, recorder, parent.user_id), write=False)


# --------------------------------------------------------------------- CHILD_DELETED and guards
@pytest.mark.req("FR-131")  # US8 re-tag (T408)
def test_a_child_deletion_record_keeps_identifiers_only(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    child_id = uuid.UUID(create_child(bclient, parent, display_name="Kiddo").json()["id"])
    recorder, uow = recorder_context(business_app)
    ctx = AuditContext(actor_user_id=parent.user_id, actor_role="PARENT", source_ip=CLIENT_IP)
    uow.run(
        lambda u: recorder.record_household_change(
            u,
            ctx,
            parent_id=parent.user_id,
            action="CHILD_DELETED",
            target_type="CHILD",
            target_id=child_id,
            previous_value=None,
            new_value=None,
        )
    )
    row = records(business_app, parent.user_id)[-1]
    assert (row.action, row.target_type, row.target_id) == (
        "CHILD_DELETED",
        "CHILD",
        str(child_id),
    )
    assert (row.previous_value, row.new_value) == (None, None)
    # Any value on a deletion record is refused.
    with pytest.raises(ValueError, match="identifiers only"):
        uow.run(
            lambda u: recorder.record_household_change(
                u,
                ctx,
                parent_id=parent.user_id,
                action="CHILD_DELETED",
                target_type="CHILD",
                target_id=child_id,
                previous_value={"version": 1},
                new_value=None,
            )
        )


@pytest.mark.parametrize("field", ["email", "display_name", "age_band", "time_zone", "password"])
def test_the_recorder_refuses_a_real_value_for_a_protected_field(
    business_app: Any, parent: Session, field: str
) -> None:
    recorder, uow = recorder_context(business_app)
    ctx = AuditContext(actor_user_id=parent.user_id, actor_role="PARENT", source_ip=CLIENT_IP)
    with pytest.raises(ValueError, match=r"\[changed\]"):
        uow.run(
            lambda u: recorder.record_household_change(
                u,
                ctx,
                parent_id=parent.user_id,
                action="CHILD_UPDATED",
                target_type="CHILD",
                target_id=uuid.uuid4(),
                previous_value={field: "real value"},
                new_value={field: CHANGED},
            )
        )


def _insert_row(app: Any, parent_id: uuid.UUID) -> None:
    with app.state.container.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO household_audit_records (id, parent_id, seq, action, target_type, "
                "target_id, actor_type, actor_user_id, occurred_at, source_ip_enc, previous_value,"
                " new_value, prev_hash, record_hash, hash_version) VALUES (:id, :p, 999,"
                " 'CHILD_DELETED', 'CHILD', :t, 'PARENT', :p, '2026-11-29T08:00:00.000000Z',"
                " x'00', NULL, NULL, zeroblob(32), zeroblob(32), 2)"
            ),
            {"id": str(uuid.uuid4()), "p": str(parent_id), "t": str(uuid.uuid4())},
        )


def test_household_audit_records_cannot_be_edited_or_deleted(
    business_app: Any, parent: Session
) -> None:
    _insert_row(business_app, parent.user_id)
    engine = business_app.state.container.engine
    for statement in (
        "UPDATE household_audit_records SET action = 'CHILD_CREATED'",
        "DELETE FROM household_audit_records",
    ):
        with pytest.raises(IntegrityError, match="append-only"), engine.begin() as conn:
            conn.execute(text(statement))
    assert records(business_app, parent.user_id)


def test_household_audit_records_are_deleted_only_with_a_purged_account(
    business_app: Any, parent: Session
) -> None:
    _insert_row(business_app, parent.user_id)
    with business_app.state.container.engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET status = 'PURGING' WHERE id = :p"), {"p": str(parent.user_id)}
        )
        conn.execute(
            text("DELETE FROM household_audit_records WHERE parent_id = :p"),
            {"p": str(parent.user_id)},
        )
    assert records(business_app, parent.user_id) == []


# --------------------------------------------------------------------- admin audit marker rule
def test_admin_audit_values_mark_personal_fields_as_changed(
    business_app: Any, bclient: TestClient, admin: Session, account: Account
) -> None:
    bclient.post(
        f"{API}/admin/parents/{account.user_id}/temporary-password", headers=admin.headers()
    )
    with business_app.state.container.engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT action, previous_value, new_value FROM admin_audit_records "
                "WHERE target_id = :t ORDER BY occurred_at, action"
            ),
            {"t": str(account.user_id)},
        ).all()
    by_action = {r.action: r for r in rows}
    provisioned = json.loads(by_action["PARENT_PROVISIONED"].new_value)
    assert {k: provisioned[k] for k in ("email", "display_name", "password")} == {
        "email": CHANGED,
        "display_name": CHANGED,
        "password": CHANGED,
    }
    reset = by_action["TEMP_PASSWORD_RESET"]
    assert json.loads(reset.previous_value)["password"] == CHANGED
    assert json.loads(reset.new_value)["password"] == CHANGED
    stored = " ".join(f"{r.previous_value} {r.new_value}" for r in rows)
    assert EMAIL not in stored
    assert "Pat" not in stored


# --------------------------------------------------------------------- no client address (T272)
NO_ADDRESS = (503, "CLIENT_ADDRESS_UNAVAILABLE")


def _without_client_address(app: Any) -> TestClient:
    """A client whose requests reach the application with no peer address at all."""

    async def asgi(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await app(scope, receive, send)

    return TestClient(asgi, base_url="https://testserver", raise_server_exceptions=False)


def _refusal(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def _row(app: Any, sql: str, **params: Any) -> tuple[Any, ...]:
    with app.state.container.engine.connect() as conn:
        return tuple(conn.execute(text(sql), params).one())


def _audit_counts(app: Any) -> tuple[int, int]:
    return _row(
        app,
        "SELECT (SELECT COUNT(*) FROM household_audit_records),"
        " (SELECT COUNT(*) FROM admin_audit_records)",
    )


@pytest.mark.req("FR-010")
def test_a_change_without_a_client_address_is_refused_with_its_own_error(
    business_app: Any, bclient: TestClient, admin: Session, account: Account, parent: Session
) -> None:
    """Spec edge case "Account or child-profile change without a client address" (T272, F3).

    Every change that needs an audit record with the source address is refused with
    503 CLIENT_ADDRESS_UNAVAILABLE, and nothing changes: no account, child, or audit record.
    """
    child = create_child(bclient, parent, display_name="Kiddo").json()
    users_before = _row(business_app, "SELECT COUNT(*) FROM users")
    child_before = _row(business_app, "SELECT version FROM children WHERE id = :id", id=child["id"])
    profile_before = bclient.get(f"{API}/parents/me", headers=parent.headers()).json()
    audit_before = _audit_counts(business_app)
    no_ip = _without_client_address(business_app)

    refused = {
        "password change": change_password(no_ip, parent, PASSWORD, NEW_PASSWORD),
        "profile update": no_ip.patch(
            f"{API}/parents/me", json={"display_name": "Patricia"}, headers=parent.headers()
        ),
        "child create": create_child(no_ip, parent, display_name="Kiddy"),
        "child update": no_ip.patch(
            f"{API}/children/{child['id']}",
            json={"display_name": "Kiddy", "version": child["version"]},
            headers=parent.headers(),
        ),
        "admin provisioning": no_ip.post(
            f"{API}/admin/parents",
            json={"email": "new.parent@example.com", "display_name": "New"},
            headers=admin.headers(),
        ),
        "admin reset": no_ip.post(
            f"{API}/admin/parents/{account.user_id}/temporary-password", headers=admin.headers()
        ),
    }
    assert {name: _refusal(r) for name, r in refused.items()} == dict.fromkeys(refused, NO_ADDRESS)

    assert _audit_counts(business_app) == audit_before
    assert _row(business_app, "SELECT COUNT(*) FROM users") == users_before
    assert (
        _row(business_app, "SELECT version FROM children WHERE id = :id", id=child["id"])
        == child_before
    )
    assert len(bclient.get(f"{API}/children", headers=parent.headers()).json()["items"]) == 1
    assert bclient.get(f"{API}/parents/me", headers=parent.headers()).json() == profile_before
    # The password and the sessions are unchanged: the old password still signs in.
    assert bclient.get(f"{API}/auth/session", headers=parent.headers()).status_code == 200
    assert sign_in(business_app, account.email, account.password).user_id == parent.user_id


@pytest.mark.req("FR-010")
def test_an_admins_own_password_change_needs_no_client_address(
    business_app: Any, admin: Session
) -> None:
    """R-14: an admin's own password change writes no audit record, so it is not refused."""
    audit_before = _audit_counts(business_app)
    no_ip = _without_client_address(business_app)
    assert change_password(no_ip, admin, PASSWORD, NEW_PASSWORD).status_code == 204
    assert _audit_counts(business_app) == audit_before
