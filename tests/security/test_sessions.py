"""Session security (tasks T062; FR-005, FR-006; R-08, R-09)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from ogk.modules.identity.domain.model import Session as StoredSession
from ogk.platform.clock import FakeClock
from ogk.platform.security.passwords import PasswordHasher
from ogk.platform.security.tokens import TokenGenerator
from tests._support.accounts import (
    API,
    NEW_PASSWORD,
    PASSWORD,
    Session,
    active_parent,
    bootstrap_admin,
    change_password,
    documentation_ip,
    identity,
    login_http,
    session_from,
    sign_in,
)

pytestmark = pytest.mark.security
EMAIL = "parent@example.com"


@pytest.fixture
def parent(business_app: Any, bclient: TestClient) -> Session:
    admin_account = bootstrap_admin(business_app)
    admin = sign_in(business_app, admin_account.email, admin_account.password)
    account = active_parent(business_app, bclient, admin, EMAIL)
    return sign_in(business_app, account.email, account.password)


def rows(app: Any, sql: str, **params: Any) -> list[Any]:
    with app.state.container.engine.connect() as conn:
        return list(conn.execute(text(sql), params).all())


@pytest.mark.req("FR-005")
def test_sessions_expire_twelve_hours_after_sign_in_even_when_active(
    bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    # A request every 25 minutes keeps the session clear of the 30-minute idle timeout (T260),
    # but never extends the 12-hour absolute limit.
    for _ in range(28):  # 28 x 25 min = 11 h 40 min
        fake_clock.advance(minutes=25)
        assert bclient.get(f"{API}/parents/me", headers=parent.headers()).status_code == 200
    fake_clock.advance(minutes=19, seconds=59)
    assert bclient.get(f"{API}/parents/me", headers=parent.headers()).status_code == 200
    fake_clock.advance(seconds=1)
    r = bclient.get(f"{API}/parents/me", headers=parent.headers())
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "SESSION_EXPIRED"
    # The expired session was revoked; later use looks like any unknown session.
    again = bclient.get(f"{API}/parents/me", headers=parent.headers())
    assert (again.status_code, again.json()["error"]["code"]) == (401, "UNAUTHENTICATED")


# --------------------------------------------------------------------- idle timeout (T260)
BACKGROUND = {"X-OGK-Background": "1"}


def me(client: TestClient, session: Session, **extra: str) -> Any:
    return client.get(f"{API}/parents/me", headers={**session.headers(), **extra})


def session_row(app: Any, session: Session) -> Any:
    digest = TokenGenerator.hash_token(session.token)
    [row] = rows(
        app, "SELECT last_used_at, revoked_at FROM sessions WHERE token_hash = :h", h=digest
    )
    return row


def at(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.mark.req("FR-005")
def test_a_session_idle_for_more_than_thirty_minutes_is_refused(
    bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    """US1.7: 30 minutes without a request ends the session."""
    fake_clock.advance(minutes=30)
    assert me(bclient, parent).status_code == 200  # exactly 30 minutes idle is still allowed
    fake_clock.advance(minutes=30, seconds=1)
    r = me(bclient, parent)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "SESSION_EXPIRED"


@pytest.mark.req("FR-005")
def test_an_idle_expired_session_is_revoked_on_the_server(
    business_app: Any, bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    fake_clock.advance(minutes=31)
    assert me(bclient, parent).status_code == 401
    expired_at = fake_clock.now()
    row = session_row(business_app, parent)
    assert row.revoked_at is not None
    assert at(row.revoked_at) == expired_at
    # It stays dead: neither a later request nor the CSRF-protected logout revives it.
    fake_clock.advance(seconds=1)
    later = me(bclient, parent)
    assert (later.status_code, later.json()["error"]["code"]) == (401, "UNAUTHENTICATED")
    logout = bclient.post(f"{API}/auth/logout", headers=parent.headers())
    assert logout.status_code == 401


@pytest.mark.req("FR-005")
def test_background_requests_do_not_keep_a_session_alive(
    business_app: Any, bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    """FR-005: requests marked X-OGK-Background: 1 are served but are not activity."""
    signed_in = at(session_row(business_app, parent).last_used_at)
    for _ in range(3):  # automatic polling every 10 minutes
        fake_clock.advance(minutes=10)
        assert me(bclient, parent, **BACKGROUND).status_code == 200
        assert at(session_row(business_app, parent).last_used_at) == signed_in
    fake_clock.advance(seconds=1)  # 30 min 1 s after the last real activity
    r = me(bclient, parent, **BACKGROUND)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "SESSION_EXPIRED"


@pytest.mark.req("FR-005")
def test_other_header_values_count_as_activity(
    business_app: Any, bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    fake_clock.advance(minutes=10)
    assert me(bclient, parent, **{"X-OGK-Background": "0"}).status_code == 200
    assert at(session_row(business_app, parent).last_used_at) == fake_clock.now()


@pytest.mark.req("FR-005")
def test_last_used_at_is_written_at_most_once_a_minute(
    business_app: Any, bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    signed_in = at(session_row(business_app, parent).last_used_at)
    assert signed_in == fake_clock.now()
    for seconds in (10, 20, 29):  # 59 s after sign-in in total
        fake_clock.advance(seconds=seconds)
        assert me(bclient, parent).status_code == 200
        assert at(session_row(business_app, parent).last_used_at) == signed_in
    fake_clock.advance(seconds=1)  # 60 s after the last write
    assert me(bclient, parent).status_code == 200
    written = at(session_row(business_app, parent).last_used_at)
    assert written == signed_in + dt.timedelta(seconds=60)
    fake_clock.advance(seconds=59)
    assert me(bclient, parent).status_code == 200
    assert at(session_row(business_app, parent).last_used_at) == written


@pytest.mark.req("FR-005")
def test_regular_requests_keep_a_session_alive_past_thirty_minutes(
    bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    for _ in range(4):  # 80 minutes of activity, never 30 minutes idle
        fake_clock.advance(minutes=20)
        assert me(bclient, parent).status_code == 200
    fake_clock.advance(minutes=30, seconds=1)
    assert me(bclient, parent).status_code == 401


@pytest.mark.req("FR-006")
def test_logout_revokes_the_session_row(
    business_app: Any, bclient: TestClient, parent: Session, fake_clock: FakeClock
) -> None:
    assert bclient.post(f"{API}/auth/logout", headers=parent.headers()).status_code == 204
    digest = TokenGenerator.hash_token(parent.token)
    [row] = rows(business_app, "SELECT revoked_at FROM sessions WHERE token_hash = :h", h=digest)
    assert row.revoked_at == "2026-11-29T08:00:00.000000Z"
    for method, path in (("GET", "/parents/me"), ("POST", "/auth/logout"), ("GET", "/children")):
        assert bclient.request(method, f"{API}{path}", headers=parent.headers()).status_code == 401


@pytest.mark.req("FR-006a")
def test_a_password_change_revokes_every_other_session(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    others = [sign_in(business_app, EMAIL, PASSWORD) for _ in range(3)]
    assert change_password(bclient, parent, PASSWORD, NEW_PASSWORD).status_code == 204
    for other in others:
        assert bclient.get(f"{API}/parents/me", headers=other.headers()).status_code == 401
    assert bclient.get(f"{API}/parents/me", headers=parent.headers()).status_code == 200
    active = rows(
        business_app,
        "SELECT id FROM sessions WHERE user_id = :u AND revoked_at IS NULL",
        u=str(parent.user_id),
    )
    assert len(active) == 1


def test_only_token_hashes_are_stored(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    stored = rows(business_app, "SELECT token_hash, csrf_token_hash FROM sessions")
    assert stored
    blob = b"".join(r.token_hash + r.csrf_token_hash for r in stored)
    assert parent.token.encode() not in blob
    assert parent.csrf_token.encode() not in blob
    assert TokenGenerator.hash_token(parent.token) in {r.token_hash for r in stored}


class CountingHasher(PasswordHasher):
    def __init__(self) -> None:
        super().__init__(time_cost=1, memory_cost=64, parallelism=1)
        self.verifications = 0

    def verify(self, password_hash: str, password: str) -> bool:
        self.verifications += 1
        return super().verify(password_hash, password)


@pytest.fixture
def fast_hasher() -> CountingHasher:
    return CountingHasher()


@pytest.mark.req("FR-001", "FR-003")
def test_locked_unknown_and_wrong_password_logins_cost_the_same_hash_verification(
    bclient: TestClient, parent: Session, fast_hasher: CountingHasher
) -> None:
    """US1.8, US1.10 (T258): every refused sign-in pays for exactly one password hash check."""
    hasher = fast_hasher

    def cost(email: str, password: str) -> int:
        before = hasher.verifications
        login_http(bclient, email, password)
        return hasher.verifications - before

    wrong = cost(EMAIL, "Wrong-Password-1")
    unknown = cost("nobody@example.com", "Wrong-Password-1")
    for _ in range(4):
        login_http(bclient, EMAIL, "Wrong-Password-1")  # the fifth failure locks the account
    locked = cost(EMAIL, PASSWORD)
    assert (wrong, unknown, locked) == (1, 1, 1)


@pytest.mark.req("FR-003")
def test_security_events_are_recorded_without_secrets(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    for _ in range(5):
        login_http(bclient, EMAIL, "Wrong-Password-1")
    login_http(bclient, EMAIL, PASSWORD)  # refused: locked
    login_http(bclient, "nobody@example.com", "Wrong-Password-2")
    bclient.post(f"{API}/auth/logout", headers=parent.headers())
    events = rows(
        business_app,
        "SELECT type, user_id, source_ip_enc, reason_code FROM security_events ORDER BY rowid",
    )
    kinds = [e.type for e in events]
    assert kinds.count("LOGIN_FAILED") == 7
    assert "ACCOUNT_LOCKED" in kinds
    # The refused attempt while locked is still recorded, with its internal reason (T259).
    assert [e.reason_code for e in events if e.type == "LOGIN_FAILED"].count("ACCOUNT_LOCKED") == 1
    assert "LOGOUT" in kinds
    assert "LOGIN_SUCCEEDED" in kinds
    for event in events:
        assert event.source_ip_enc is not None
        assert event.reason_code is None or event.reason_code.isupper()
        assert b"testclient" not in event.source_ip_enc
    unknown = [e for e in events if e.reason_code == "UNKNOWN_ACCOUNT"]
    assert len(unknown) == 1
    assert unknown[0].user_id is None
    dump = repr(events)
    for secret in (
        PASSWORD,
        "Wrong-Password-1",
        "Wrong-Password-2",
        parent.token,
        EMAIL,
        "nobody@example.com",
    ):
        assert secret not in dump


@pytest.mark.req("FR-005")
def test_a_disabled_account_loses_its_sessions_at_once(
    business_app: Any, bclient: TestClient, parent: Session
) -> None:
    # Disabling is US12; the resolver already refuses sessions of accounts that are not active.
    with business_app.state.container.engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET status = 'DISABLED' WHERE id = :id"), {"id": str(parent.user_id)}
        )
    assert bclient.get(f"{API}/parents/me", headers=parent.headers()).status_code == 401
    assert login_http(bclient, EMAIL, PASSWORD).status_code == 401


def test_a_login_over_http_yields_a_usable_session(bclient: TestClient, parent: Session) -> None:
    session = session_from(login_http(bclient, EMAIL, PASSWORD))
    assert bclient.get(f"{API}/parents/me", headers=session.headers()).status_code == 200


# ------------------------------------------- revocation during the activity write (T269, F1)
Revoke = Callable[[Any, uuid.UUID, uuid.UUID, FakeClock], None]


def _session_id(app: Any, session: Session) -> uuid.UUID:
    digest = TokenGenerator.hash_token(session.token)
    [row] = rows(app, "SELECT id FROM sessions WHERE token_hash = :h", h=digest)
    return uuid.UUID(str(row.id))


def _by_logout(app: Any, victim: uuid.UUID, other: uuid.UUID, clock: FakeClock) -> None:
    identity(app).logout.execute(session_id=victim, source_ip=documentation_ip())


def _by_password_change(app: Any, victim: uuid.UUID, other: uuid.UUID, clock: FakeClock) -> None:
    [owner] = rows(app, "SELECT user_id FROM sessions WHERE id = :i", i=str(other))
    identity(app).change_password.execute(
        user_id=uuid.UUID(str(owner.user_id)),
        session_id=other,
        current_password=PASSWORD,
        new_password=NEW_PASSWORD,
        source_ip=documentation_ip(),
    )


def _by_idle_expiry(app: Any, victim: uuid.UUID, other: uuid.UUID, clock: FakeClock) -> None:
    identity(app).resolve_session._expire(victim, clock.now())


@pytest.mark.red(story="US1")
@pytest.mark.req("FR-006", "FR-006a")
@pytest.mark.parametrize(
    "revoke",
    [_by_logout, _by_password_change, _by_idle_expiry],
    ids=["logout", "password-change", "idle-expiry"],
)
def test_a_session_revoked_during_its_activity_write_stays_revoked(
    business_app: Any,
    bclient: TestClient,
    parent: Session,
    fake_clock: FakeClock,
    *,
    monkeypatch: pytest.MonkeyPatch,
    revoke: Revoke,
) -> None:
    """F1: the activity write must never undo a revocation that happened after the lookup.

    A request reads the session (still active), then a concurrent logout, password change in
    another session, or idle expiry revokes it, and only then does the first request record its
    activity. The session must stay revoked.
    """
    other = sign_in(business_app, EMAIL, PASSWORD)
    victim_id = _session_id(business_app, parent)
    other_id = _session_id(business_app, other)
    record_use = StoredSession.record_use
    raced: list[bool] = []

    def racing_record_use(self: StoredSession, now: dt.datetime) -> bool:
        if self.id == victim_id and not raced:
            raced.append(True)  # the lookup is done; a concurrent request revokes the session now
            revoke(business_app, victim_id, other_id, fake_clock)
            assert session_row(business_app, parent).revoked_at is not None  # revoked here
        return record_use(self, now)

    monkeypatch.setattr(StoredSession, "record_use", racing_record_use)
    fake_clock.advance(minutes=2)  # past the 60 s throttle, so this request writes its activity
    me(bclient, parent)
    assert raced == [True]

    row = session_row(business_app, parent)
    assert row.revoked_at is not None, "the activity write reset revoked_at to NULL"
    later = me(bclient, parent)
    assert later.status_code == 401
