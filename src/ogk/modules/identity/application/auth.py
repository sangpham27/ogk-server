"""Sign-in, sign-out, session lookup, and password change (R-08, R-09; FR-001 - FR-007).

Password hashing never runs inside a write transaction: a sign-in reads the account, verifies the
password outside any transaction, and then records the outcome in a short ``BEGIN IMMEDIATE``
unit of work that re-reads the account. Failed attempts are committed before the error is raised,
so the lockout counter is persistent.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import NoReturn

from ogk.modules.audit.public import CHANGED
from ogk.modules.identity.application.context import IdentityContext
from ogk.modules.identity.domain.errors import InvalidCredentials, SessionExpired
from ogk.modules.identity.domain.model import (
    AccountStatus,
    EmailAddress,
    Role,
    Session,
    User,
    validate_new_password,
)
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.ratelimit import SlidingWindowRateLimiter
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import (
    ClientAddressUnavailable,
    InvalidValue,
    RateLimited,
    Unauthenticated,
)

LOGIN_LIMIT = 20
LOGIN_WINDOW_SECONDS = 15 * 60


@dataclass(frozen=True, slots=True)
class LoginResult:
    user_id: uuid.UUID
    role: Role
    session_token: str
    csrf_token: str
    expires_at: dt.datetime
    must_change_password: bool


@dataclass(frozen=True, slots=True)
class ActiveSession:
    session_id: uuid.UUID
    user_id: uuid.UUID
    role: Role
    csrf_token_hash: bytes
    must_change_password: bool


@dataclass(frozen=True, slots=True)
class SessionView:
    user_id: uuid.UUID
    role: Role
    csrf_token: str
    expires_at: dt.datetime
    must_change_password: bool


def _parse_email(text: str) -> EmailAddress | None:
    try:
        return EmailAddress(text)
    except InvalidValue:
        return None


class Login:
    def __init__(self, ctx: IdentityContext, limiter: SlidingWindowRateLimiter) -> None:
        self._ctx = ctx
        self._limiter = limiter

    def execute(self, *, email: str, password: str, source_ip: str | None) -> LoginResult:
        ctx = self._ctx
        decision = self._limiter.hit(source_ip)
        if not decision.allowed:
            ctx.uow.run(
                lambda uow: ctx.security_event(
                    uow, "RATE_LIMITED", user_id=None, source_ip=source_ip, reason_code="LOGIN"
                )
            )
            raise RateLimited(decision.retry_after_seconds)

        user = self._find(email)
        now = ctx.clock.now()
        if user is None:
            ctx.hasher.dummy_verify(password)  # same cost as a wrong password (R-09)
            self._fail(None, source_ip, "UNKNOWN_ACCOUNT")
        if user.status is not AccountStatus.ACTIVE:
            ctx.hasher.dummy_verify(password)
            self._fail(user.id, source_ip, "ACCOUNT_INACTIVE")
        if user.is_locked(now):
            # Same cost and same answer as a wrong password: a lock must not reveal that the
            # account exists (FR-003, R-09).
            ctx.hasher.dummy_verify(password)
            self._fail(user.id, source_ip, "ACCOUNT_LOCKED")
        verified_hash = user.password_hash
        correct = ctx.hasher.verify(verified_hash, password)
        rehash = (
            ctx.hasher.hash(password)
            if correct and ctx.hasher.needs_rehash(verified_hash)
            else None
        )
        token, csrf = ctx.tokens.new_token(), ctx.tokens.new_token()

        def record(uow: UnitOfWork) -> LoginResult | Exception:
            users = ctx.users(uow)
            current = users.get(user.id)
            now = ctx.clock.now()
            if current is None or not current.may_attempt_sign_in(now):
                if current is not None and current.is_locked(now):
                    ctx.security_event(
                        uow,
                        "LOGIN_FAILED",
                        user_id=current.id,
                        source_ip=source_ip,
                        reason_code="ACCOUNT_LOCKED",
                    )
                    return InvalidCredentials()
                ctx.security_event(
                    uow,
                    "LOGIN_FAILED",
                    user_id=user.id,
                    source_ip=source_ip,
                    reason_code="ACCOUNT_INACTIVE",
                )
                return InvalidCredentials()
            if current.password_hash != verified_hash:
                # The password changed while this attempt was being verified.
                ctx.security_event(
                    uow,
                    "LOGIN_FAILED",
                    user_id=current.id,
                    source_ip=source_ip,
                    reason_code="CREDENTIALS_CHANGED",
                )
                return InvalidCredentials()
            if not correct:
                locked = current.record_failed_login(now)
                users.save(current)
                ctx.security_event(
                    uow,
                    "LOGIN_FAILED",
                    user_id=current.id,
                    source_ip=source_ip,
                    reason_code="WRONG_PASSWORD",
                )
                if locked:
                    ctx.security_event(
                        uow, "ACCOUNT_LOCKED", user_id=current.id, source_ip=source_ip
                    )
                return InvalidCredentials()
            if current.temporary_password_expired(now):
                ctx.security_event(
                    uow,
                    "LOGIN_FAILED",
                    user_id=current.id,
                    source_ip=source_ip,
                    reason_code="TEMPORARY_PASSWORD_EXPIRED",
                )
                return InvalidCredentials()
            return self._start_session(
                uow,
                user=current,
                now=now,
                token=token,
                csrf=csrf,
                rehash=rehash,
                source_ip=source_ip,
            )

        outcome = ctx.uow.run(record)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def _start_session(
        self,
        uow: UnitOfWork,
        *,
        user: User,
        now: dt.datetime,
        token: str,
        csrf: str,
        rehash: str | None,
        source_ip: str | None,
    ) -> LoginResult:
        ctx = self._ctx
        user.record_successful_login(now)
        if rehash is not None:
            user.rehash(rehash)
        ctx.users(uow).save(user)
        session = Session.start(
            ctx.ids.new_id(), user.id, now, password_change_only=user.must_change_password
        )
        ctx.sessions(uow).add(session, ctx.tokens.hash_token(token), ctx.tokens.hash_token(csrf))
        ctx.security_event(uow, "LOGIN_SUCCEEDED", user_id=user.id, source_ip=source_ip)
        return LoginResult(
            user_id=user.id,
            role=user.role,
            session_token=token,
            csrf_token=csrf,
            expires_at=session.expires_at,
            must_change_password=user.must_change_password,
        )

    def _find(self, email: str) -> User | None:
        address = _parse_email(email)
        if address is None:
            return None
        return self._ctx.uow.run(lambda uow: self._ctx.users(uow).by_email(address), write=False)

    def _fail(self, user_id: uuid.UUID | None, source_ip: str | None, reason: str) -> NoReturn:
        self._ctx.uow.run(
            lambda uow: self._ctx.security_event(
                uow, "LOGIN_FAILED", user_id=user_id, source_ip=source_ip, reason_code=reason
            )
        )
        raise InvalidCredentials()


class ResolveSession:
    """Look up the active session of a presented token (the session ``PrincipalResolver``)."""

    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def execute(self, token: str, *, activity: bool = True) -> ActiveSession | None:
        """Return the active session, or None.

        A session that has just ended (30 minutes idle or 12 h after sign-in) is revoked and
        ``SessionExpired`` is raised; afterwards it is simply unknown. ``activity`` is False for
        requests the client marks as background, which never move ``last_used_at`` (FR-005).
        """
        ctx = self._ctx
        digest = ctx.tokens.hash_token(token)
        now = ctx.clock.now()

        def lookup(uow: UnitOfWork) -> tuple[Session, ActiveSession | None] | None:
            found = ctx.sessions(uow).by_token_hash(digest)
            if found is None:
                return None
            session, csrf_hash = found
            if not session.is_active(now):
                return session, None
            user = ctx.users(uow).get(session.user_id)
            if user is None or user.status is not AccountStatus.ACTIVE:
                return session, None
            return session, ActiveSession(
                session_id=session.id,
                user_id=user.id,
                role=user.role,
                csrf_token_hash=csrf_hash,
                must_change_password=user.must_change_password,
            )

        found = ctx.uow.run(lookup, write=False)
        if found is None:
            return None
        session, active = found
        if session.has_expired(now):
            self._expire(session.id, now)
            raise SessionExpired()
        if active is not None and activity and session.record_use(now):
            # Only last_used_at, only while not revoked: a logout, password change, or expiry
            # that happened after the lookup above must stay in force (FR-006, FR-006a).
            last_used_at = session.last_used_at
            ctx.uow.run(lambda uow: ctx.sessions(uow).touch(session.id, last_used_at))
        return active

    def _expire(self, session_id: uuid.UUID, now: dt.datetime) -> None:
        ctx = self._ctx

        def revoke(uow: UnitOfWork) -> None:
            sessions = ctx.sessions(uow)
            current = sessions.get(session_id)
            if current is not None and current.revoked_at is None:
                current.revoke(now)
                sessions.save(current)

        ctx.uow.run(revoke)


class Logout:
    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def execute(self, *, session_id: uuid.UUID, source_ip: str | None) -> None:
        ctx = self._ctx

        def revoke(uow: UnitOfWork) -> None:
            sessions = ctx.sessions(uow)
            session = sessions.get(session_id)
            if session is None:
                return
            session.revoke(ctx.clock.now())
            sessions.save(session)
            ctx.security_event(uow, "LOGOUT", user_id=session.user_id, source_ip=source_ip)

        ctx.uow.run(revoke)


class GetSession:
    """Return the session and issue a fresh CSRF token for it (contract: ``GET /auth/session``)."""

    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def execute(self, *, session_id: uuid.UUID) -> SessionView:
        ctx = self._ctx
        csrf = ctx.tokens.new_token()

        def reissue(uow: UnitOfWork) -> SessionView:
            session = ctx.sessions(uow).get(session_id)
            user = None if session is None else ctx.users(uow).get(session.user_id)
            if session is None or user is None or not session.is_active(ctx.clock.now()):
                raise Unauthenticated()
            ctx.sessions(uow).set_csrf_hash(session_id, ctx.tokens.hash_token(csrf))
            return SessionView(
                user_id=user.id,
                role=user.role,
                csrf_token=csrf,
                expires_at=session.expires_at,
                must_change_password=user.must_change_password,
            )

        return ctx.uow.run(reissue)


class ChangePassword:
    """Change one's own password; every other session of the user is revoked (R-08)."""

    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def execute(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        current_password: str,
        new_password: str,
        source_ip: str | None,
    ) -> None:
        ctx = self._ctx
        user = ctx.uow.run(lambda uow: ctx.users(uow).get(user_id), write=False)
        if user is None:
            raise Unauthenticated()
        if user.role is Role.PARENT and not source_ip:
            # A parent's change is household-audited with its source address (FR-073a): refuse
            # it before verifying or writing anything (R-14).
            raise ClientAddressUnavailable()
        validate_new_password(new_password, email=user.email.value, current=current_password)
        verified_hash = user.password_hash
        if not ctx.hasher.verify(verified_hash, current_password):
            ctx.uow.run(
                lambda uow: ctx.security_event(
                    uow,
                    "PASSWORD_CHANGE_FAILED",
                    user_id=user_id,
                    source_ip=source_ip,
                    reason_code="WRONG_PASSWORD",
                )
            )
            raise InvalidCredentials()
        new_hash = ctx.hasher.hash(new_password)

        def change(uow: UnitOfWork) -> None:
            users, sessions = ctx.users(uow), ctx.sessions(uow)
            current = users.get(user_id)
            if current is None or current.password_hash != verified_hash:
                raise InvalidCredentials()
            now = ctx.clock.now()
            was_temporary = current.must_change_password
            current.change_password(new_hash, now)
            users.save(current)
            sessions.revoke_all(user_id, now, except_id=session_id)
            session = sessions.get(session_id)
            if session is not None:
                session.password_change_only = False
                sessions.save(session)
            ctx.security_event(uow, "PASSWORD_CHANGED", user_id=user_id, source_ip=source_ip)
            if current.role is Role.PARENT:
                before: dict[str, object] = {"password": CHANGED}
                after: dict[str, object] = {"password": CHANGED}
                if was_temporary != current.must_change_password:
                    before["must_change_password"] = was_temporary
                    after["must_change_password"] = current.must_change_password
                ctx.audit.record_household_change(
                    uow,
                    AuditContext(actor_user_id=user_id, actor_role="PARENT", source_ip=source_ip),
                    parent_id=user_id,
                    action="PASSWORD_CHANGED",
                    target_type="PARENT_ACCOUNT",
                    target_id=user_id,
                    previous_value=before,
                    new_value=after,
                )

        ctx.uow.run(change)
