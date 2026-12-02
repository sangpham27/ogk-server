"""Identity domain rules: password policy, lockout, temporary password (tasks T060; R-08, R-09)."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from ogk.modules.identity.domain.model import (
    ACTIVITY_WRITE_INTERVAL,
    IDLE_TIMEOUT,
    LOCKOUT,
    MAX_FAILED_LOGINS,
    SESSION_LIFETIME,
    TEMPORARY_PASSWORD_TTL,
    AccountStatus,
    EmailAddress,
    Role,
    Session,
    User,
    validate_new_password,
)
from ogk.shared.domain.errors import InvalidValue

pytestmark = pytest.mark.unit
NOW = dt.datetime(2026, 11, 29, 8, 0, tzinfo=dt.UTC)


def user(**overrides: object) -> User:
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "role": Role.PARENT,
        "email": EmailAddress("parent@example.com"),
        "display_name": "Parent",
        "password_hash": "hash",
        "must_change_password": False,
        "temp_password_expires_at": None,
        "status": AccountStatus.ACTIVE,
        "failed_login_count": 0,
        "locked_until": None,
        "password_changed_at": NOW,
        "created_by_user_id": None,
        "version": 1,
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    return User(**values)  # type: ignore[arg-type]


def issue(exc: pytest.ExceptionInfo[InvalidValue]) -> tuple[str, str]:
    detail = exc.value.details[0]
    return detail["field"], detail["issue"]


# --------------------------------------------------------------------- password policy (FR-002)
@pytest.mark.req("FR-002")
@pytest.mark.parametrize("password", ["", "a", "123456789", "ninechars"])
def test_passwords_shorter_than_ten_characters_are_rejected(password: str) -> None:
    with pytest.raises(InvalidValue) as exc:
        validate_new_password(password, email="parent@example.com")
    assert issue(exc) == ("new_password", "PASSWORD_TOO_SHORT")


@pytest.mark.req("FR-002")
def test_ten_and_128_character_passwords_are_accepted() -> None:
    validate_new_password("a" * 10, email="parent@example.com")
    validate_new_password("b" * 128, email="parent@example.com")


@pytest.mark.req("FR-002")
def test_passwords_longer_than_128_characters_are_rejected() -> None:
    with pytest.raises(InvalidValue) as exc:
        validate_new_password("c" * 129, email="parent@example.com")
    assert issue(exc) == ("new_password", "PASSWORD_TOO_LONG")


@pytest.mark.req("FR-002")
@pytest.mark.parametrize("variant", ["parent@example.com", "  Parent@Example.COM "])
def test_a_password_equal_to_the_email_is_rejected(variant: str) -> None:
    with pytest.raises(InvalidValue) as exc:
        validate_new_password(variant, email="parent@example.com")
    assert issue(exc) == ("new_password", "PASSWORD_EQUALS_EMAIL")


@pytest.mark.req("FR-002")
def test_the_new_password_must_differ_from_the_current_one() -> None:
    with pytest.raises(InvalidValue) as exc:
        validate_new_password("Same-Password-1", email="p@example.com", current="Same-Password-1")
    assert issue(exc) == ("new_password", "PASSWORD_UNCHANGED")


def test_length_counts_characters_not_bytes() -> None:
    validate_new_password("ü" * 10, email="parent@example.com")


# --------------------------------------------------------------------- email addresses
@pytest.mark.parametrize(
    "text",
    [
        "",
        "no-at-sign",
        "@example.com",
        "a@",
        "a@b",
        "a b@example.com",
        "a@@example.com",
        "x" * 65 + "@example.com",
        "a@" + "d" * 250 + ".com",
    ],
)
def test_malformed_email_addresses_are_rejected(text: str) -> None:
    with pytest.raises(InvalidValue) as exc:
        EmailAddress(text)
    assert issue(exc) == ("email", "INVALID_EMAIL")


def test_email_addresses_are_trimmed_and_compared_case_insensitively() -> None:
    email = EmailAddress("  Parent@Example.com ")
    assert email.value == "Parent@Example.com"
    assert email.normalized == "parent@example.com"
    assert email == EmailAddress("parent@example.com")


# --------------------------------------------------------------------- lockout (FR-003)
@pytest.mark.req("FR-003")
def test_five_consecutive_failures_lock_the_account_for_fifteen_minutes() -> None:
    assert MAX_FAILED_LOGINS == 5
    assert dt.timedelta(minutes=15) == LOCKOUT
    account = user()
    for attempt in range(1, 5):
        assert account.record_failed_login(NOW) is False, attempt
        assert not account.is_locked(NOW)
    assert account.record_failed_login(NOW) is True
    assert account.locked_until == NOW + LOCKOUT
    assert account.is_locked(NOW + LOCKOUT - dt.timedelta(seconds=1))
    assert not account.is_locked(NOW + LOCKOUT)


@pytest.mark.req("FR-003")
def test_the_remaining_lock_time_is_reported_in_whole_seconds() -> None:
    account = user(locked_until=NOW + dt.timedelta(minutes=15))
    assert account.lock_remaining_seconds(NOW) == 900
    assert account.lock_remaining_seconds(NOW + dt.timedelta(seconds=899.5)) == 1


@pytest.mark.req("FR-003")
def test_a_correct_password_is_rejected_while_locked() -> None:
    # The account refuses sign-in while locked; the password is not even considered.
    account = user(failed_login_count=5, locked_until=NOW + LOCKOUT)
    assert not account.may_attempt_sign_in(NOW)
    assert account.may_attempt_sign_in(NOW + LOCKOUT)


@pytest.mark.req("FR-003")
def test_a_success_resets_the_failure_counter() -> None:
    account = user(failed_login_count=4)
    account.record_successful_login(NOW)
    assert account.failed_login_count == 0
    assert account.locked_until is None
    for _ in range(4):
        assert account.record_failed_login(NOW) is False


@pytest.mark.req("FR-003")
def test_failures_after_an_expired_lock_start_a_new_count() -> None:
    account = user(failed_login_count=5, locked_until=NOW)
    later = NOW + dt.timedelta(minutes=1)
    assert account.may_attempt_sign_in(later)
    assert account.record_failed_login(later) is False
    assert account.failed_login_count == 1


@pytest.mark.req("FR-003")
def test_old_failures_do_not_age_out() -> None:
    # Session 2026-11-30: only a success or the end of a lock resets the counter.
    account = user()
    for _ in range(4):
        assert account.record_failed_login(NOW) is False
    assert account.record_failed_login(NOW + dt.timedelta(days=30)) is True


def test_only_active_accounts_may_sign_in() -> None:
    for status in (AccountStatus.DISABLED, AccountStatus.PURGING):
        assert not user(status=status).may_attempt_sign_in(NOW)


# --------------------------------------------------------------------- temporary password (R-08)
@pytest.mark.req("FR-010")
def test_the_temporary_password_expires_after_72_hours() -> None:
    assert dt.timedelta(hours=72) == TEMPORARY_PASSWORD_TTL
    account = user(must_change_password=True, temp_password_expires_at=NOW + TEMPORARY_PASSWORD_TTL)
    assert not account.temporary_password_expired(NOW + dt.timedelta(hours=71, minutes=59))
    assert account.temporary_password_expired(NOW + TEMPORARY_PASSWORD_TTL)


def test_a_permanent_password_never_expires() -> None:
    assert not user().temporary_password_expired(NOW + dt.timedelta(days=3650))


@pytest.mark.req("FR-010")
def test_changing_the_password_clears_the_temporary_state() -> None:
    account = user(must_change_password=True, temp_password_expires_at=NOW + TEMPORARY_PASSWORD_TTL)
    later = NOW + dt.timedelta(hours=1)
    account.change_password("new-hash", later)
    assert account.password_hash == "new-hash"
    assert account.must_change_password is False
    assert account.temp_password_expires_at is None
    assert account.password_changed_at == later
    assert account.version == 2


@pytest.mark.req("FR-010")
def test_a_reset_issues_a_new_temporary_password_and_clears_the_lock() -> None:
    account = user(failed_login_count=5, locked_until=NOW + LOCKOUT)
    account.reset_temporary_password("temp-hash", NOW)
    assert account.must_change_password is True
    assert account.temp_password_expires_at == NOW + TEMPORARY_PASSWORD_TTL
    assert account.failed_login_count == 0
    assert account.locked_until is None


# --------------------------------------------------------------------- sessions (FR-005)
@pytest.mark.req("FR-005")
def test_sessions_last_at_most_twelve_hours() -> None:
    assert dt.timedelta(hours=12) == SESSION_LIFETIME
    session = Session.start(uuid.uuid4(), uuid.uuid4(), NOW, password_change_only=False)
    assert session.expires_at == NOW + SESSION_LIFETIME
    # Keep it clear of the idle timeout (T262), so only the 12 h limit is tested here.
    session.record_use(NOW + SESSION_LIFETIME - dt.timedelta(minutes=1))
    assert session.is_active(NOW + SESSION_LIFETIME - dt.timedelta(microseconds=1))
    assert not session.is_active(NOW + SESSION_LIFETIME)


# --------------------------------------------------------------------- idle timeout (T260)
@pytest.mark.req("FR-005")
def test_the_idle_timeout_is_thirty_minutes_and_activity_is_written_at_most_once_a_minute() -> None:
    assert dt.timedelta(minutes=30) == IDLE_TIMEOUT
    assert dt.timedelta(seconds=60) == ACTIVITY_WRITE_INTERVAL


@pytest.mark.req("FR-005")
def test_a_new_session_was_last_used_at_sign_in() -> None:
    session = Session.start(uuid.uuid4(), uuid.uuid4(), NOW, password_change_only=False)
    assert session.last_used_at == NOW


@pytest.mark.req("FR-005")
def test_a_session_idle_for_more_than_thirty_minutes_is_inactive() -> None:
    session = Session.start(uuid.uuid4(), uuid.uuid4(), NOW, password_change_only=False)
    idle = dt.timedelta(minutes=30)
    assert session.is_active(NOW + idle)
    assert not session.is_active(NOW + idle + dt.timedelta(microseconds=1))


@pytest.mark.req("FR-005")
def test_use_is_recorded_at_most_once_a_minute() -> None:
    session = Session.start(uuid.uuid4(), uuid.uuid4(), NOW, password_change_only=False)
    record = session.record_use
    assert record(NOW + dt.timedelta(seconds=59)) is False
    assert session.last_used_at == NOW
    assert record(NOW + dt.timedelta(seconds=60)) is True
    assert session.last_used_at == NOW + dt.timedelta(seconds=60)
    assert record(NOW + dt.timedelta(seconds=119)) is False


@pytest.mark.req("FR-005")
def test_recorded_use_never_extends_the_twelve_hour_limit() -> None:
    session = Session.start(uuid.uuid4(), uuid.uuid4(), NOW, password_change_only=False)
    step = dt.timedelta(minutes=25)
    when = NOW
    while when + step < NOW + SESSION_LIFETIME:
        when += step
        assert session.is_active(when)
        session.record_use(when)
    assert not session.is_active(NOW + SESSION_LIFETIME)


@pytest.mark.req("FR-006")
def test_a_revoked_session_is_inactive() -> None:
    session = Session.start(uuid.uuid4(), uuid.uuid4(), NOW, password_change_only=False)
    session.revoke(NOW)
    assert session.revoked_at == NOW
    assert not session.is_active(NOW)
    session.revoke(NOW + dt.timedelta(hours=1))
    assert session.revoked_at == NOW  # revocation time is kept
