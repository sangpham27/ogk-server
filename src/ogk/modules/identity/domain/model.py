"""Identity domain: users, sessions, and the rules for passwords and lockout (R-08, R-09).

Standard library only. Times are timezone-aware UTC datetimes supplied by the caller's clock.
"""

from __future__ import annotations

import datetime as dt
import enum
import math
import uuid
from dataclasses import dataclass

from ogk.shared.domain.errors import InvalidValue

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 128  # bounds the hashing cost (R-09)
MAX_FAILED_LOGINS = 5
LOCKOUT = dt.timedelta(minutes=15)
TEMPORARY_PASSWORD_TTL = dt.timedelta(hours=72)
SESSION_LIFETIME = dt.timedelta(hours=12)  # absolute, never extended (FR-005)
IDLE_TIMEOUT = dt.timedelta(minutes=30)  # a session unused for longer has ended (FR-005)
ACTIVITY_WRITE_INTERVAL = dt.timedelta(seconds=60)  # last_used_at precision; limits writes (R-08)
MAX_EMAIL_LENGTH = 254
MAX_EMAIL_LOCAL_LENGTH = 64
MAX_DISPLAY_NAME_LENGTH = 64


class Role(enum.StrEnum):
    PARENT = "PARENT"
    ADMIN = "ADMIN"


class AccountStatus(enum.StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"
    PURGING = "PURGING"


@dataclass(frozen=True, slots=True)
class EmailAddress:
    """A syntactically plausible address. Equality ignores surrounding space and letter case."""

    value: str

    def __post_init__(self) -> None:
        text = self.value.strip() if isinstance(self.value, str) else ""
        local, at, domain = text.rpartition("@")
        labels = domain.split(".")
        valid = (
            at == "@"
            and 0 < len(text) <= MAX_EMAIL_LENGTH
            and 0 < len(local) <= MAX_EMAIL_LOCAL_LENGTH
            and "@" not in local
            and not any(c.isspace() for c in text)
            and len(labels) >= 2  # noqa: PLR2004 - at least a name and a top-level label
            and all(labels)
        )
        if not valid:
            raise InvalidValue("email", "INVALID_EMAIL")
        object.__setattr__(self, "value", text)

    @property
    def normalized(self) -> str:
        return self.value.casefold()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, EmailAddress) and self.normalized == other.normalized

    def __hash__(self) -> int:
        return hash(self.normalized)


def validate_display_name(text: str, field: str = "display_name") -> str:
    name = text.strip() if isinstance(text, str) else ""
    if not name:
        raise InvalidValue(field, "DISPLAY_NAME_REQUIRED")
    if len(name) > MAX_DISPLAY_NAME_LENGTH:
        raise InvalidValue(field, "DISPLAY_NAME_TOO_LONG")
    return name


def validate_new_password(password: str, *, email: str, current: str | None = None) -> None:
    """Enforce the password policy (FR-002, R-09) on a password a person chooses."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise InvalidValue("new_password", "PASSWORD_TOO_SHORT")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise InvalidValue("new_password", "PASSWORD_TOO_LONG")
    if password.strip().casefold() == email.strip().casefold():
        raise InvalidValue("new_password", "PASSWORD_EQUALS_EMAIL")
    if current is not None and password == current:
        raise InvalidValue("new_password", "PASSWORD_UNCHANGED")


@dataclass(slots=True)
class User:
    """A parent or an administrator account."""

    id: uuid.UUID
    role: Role
    email: EmailAddress
    display_name: str
    password_hash: str
    must_change_password: bool
    temp_password_expires_at: dt.datetime | None
    status: AccountStatus
    failed_login_count: int
    locked_until: dt.datetime | None
    password_changed_at: dt.datetime
    created_by_user_id: uuid.UUID | None
    version: int
    created_at: dt.datetime
    updated_at: dt.datetime

    @classmethod
    def new(
        cls,
        *,
        user_id: uuid.UUID,
        role: Role,
        email: EmailAddress,
        display_name: str,
        password_hash: str,
        temporary: bool,
        created_by_user_id: uuid.UUID | None,
        now: dt.datetime,
    ) -> User:
        return cls(
            id=user_id,
            role=role,
            email=email,
            display_name=validate_display_name(display_name),
            password_hash=password_hash,
            must_change_password=temporary,
            temp_password_expires_at=now + TEMPORARY_PASSWORD_TTL if temporary else None,
            status=AccountStatus.ACTIVE,
            failed_login_count=0,
            locked_until=None,
            password_changed_at=now,
            created_by_user_id=created_by_user_id,
            version=1,
            created_at=now,
            updated_at=now,
        )

    # ----------------------------------------------------------------- sign-in rules
    def is_locked(self, now: dt.datetime) -> bool:
        return self.locked_until is not None and now < self.locked_until

    def lock_remaining_seconds(self, now: dt.datetime) -> int:
        if self.locked_until is None or now >= self.locked_until:
            return 0
        return max(1, math.ceil((self.locked_until - now).total_seconds()))

    def may_attempt_sign_in(self, now: dt.datetime) -> bool:
        """False while locked or when the account is not active; the password is then ignored."""
        return self.status is AccountStatus.ACTIVE and not self.is_locked(now)

    def temporary_password_expired(self, now: dt.datetime) -> bool:
        return (
            self.must_change_password
            and self.temp_password_expires_at is not None
            and now >= self.temp_password_expires_at
        )

    def record_failed_login(self, now: dt.datetime) -> bool:
        """Count a wrong password. Returns True when this failure locks the account."""
        if self.locked_until is not None and now >= self.locked_until:
            self.failed_login_count = 0  # the previous lock has ended: start a new count
            self.locked_until = None
        self.failed_login_count += 1
        self._touch(now)
        if self.failed_login_count >= MAX_FAILED_LOGINS:
            self.locked_until = now + LOCKOUT
            return True
        return False

    def record_successful_login(self, now: dt.datetime) -> None:
        if self.failed_login_count or self.locked_until is not None:
            self.failed_login_count = 0
            self.locked_until = None
            self._touch(now)

    # ----------------------------------------------------------------- changes
    def change_password(self, new_hash: str, now: dt.datetime) -> None:
        self.password_hash = new_hash
        self.must_change_password = False
        self.temp_password_expires_at = None
        self.password_changed_at = now
        self._touch(now)

    def reset_temporary_password(self, temporary_hash: str, now: dt.datetime) -> None:
        self.password_hash = temporary_hash
        self.must_change_password = True
        self.temp_password_expires_at = now + TEMPORARY_PASSWORD_TTL
        self.password_changed_at = now
        self.failed_login_count = 0
        self.locked_until = None
        self._touch(now)

    def rename(self, display_name: str, now: dt.datetime) -> None:
        name = validate_display_name(display_name)
        if name != self.display_name:
            self.display_name = name
            self._touch(now)

    def rehash(self, new_hash: str) -> None:
        """Replace the hash with one using current parameters (R-09); not a user-visible change."""
        self.password_hash = new_hash

    def _touch(self, now: dt.datetime) -> None:
        self.version += 1
        self.updated_at = now


@dataclass(slots=True)
class Session:
    """A server-side parent or admin session (R-08). Only token hashes are ever stored."""

    id: uuid.UUID
    user_id: uuid.UUID
    expires_at: dt.datetime
    revoked_at: dt.datetime | None
    password_change_only: bool
    created_at: dt.datetime
    last_used_at: dt.datetime

    @classmethod
    def start(
        cls,
        session_id: uuid.UUID,
        user_id: uuid.UUID,
        now: dt.datetime,
        *,
        password_change_only: bool,
    ) -> Session:
        return cls(
            id=session_id,
            user_id=user_id,
            expires_at=now + SESSION_LIFETIME,
            revoked_at=None,
            password_change_only=password_change_only,
            created_at=now,
            last_used_at=now,
        )

    def is_active(self, now: dt.datetime) -> bool:
        """Not revoked, within 12 h of sign-in, and used within the last 30 minutes."""
        return (
            self.revoked_at is None
            and now < self.expires_at
            and now - self.last_used_at <= IDLE_TIMEOUT
        )

    def has_expired(self, now: dt.datetime) -> bool:
        """Ended by the 12 h limit or the idle timeout, and not yet revoked."""
        return self.revoked_at is None and not self.is_active(now)

    def record_use(self, now: dt.datetime) -> bool:
        """Note activity. Returns True when ``last_used_at`` moved and must be written.

        It moves at most once per ``ACTIVITY_WRITE_INTERVAL``, so the idle timeout is measured to
        within a minute while most requests cause no database write.
        """
        if now - self.last_used_at < ACTIVITY_WRITE_INTERVAL:
            return False
        self.last_used_at = now
        return True

    def revoke(self, now: dt.datetime) -> None:
        if self.revoked_at is None:
            self.revoked_at = now
