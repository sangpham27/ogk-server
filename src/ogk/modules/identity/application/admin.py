"""Account provisioning by administrators (FR-010; R-08, R-29, R-31).

Admins create parent accounts and issue temporary passwords. They never receive household data.
Provisioning is **not** replayable (R-31): the e-mail's uniqueness prevents duplicates, and the
one-time temporary password is never stored, so it cannot be returned twice.
"""

from __future__ import annotations

import datetime as dt
import secrets
import uuid
from dataclasses import dataclass

from ogk.modules.audit.public import CHANGED
from ogk.modules.identity.application.context import IdentityContext
from ogk.modules.identity.domain.errors import EmailAlreadyExists
from ogk.modules.identity.domain.model import (
    TEMPORARY_PASSWORD_TTL,
    EmailAddress,
    Role,
    User,
    validate_display_name,
    validate_new_password,
)
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import NotFound

# 56 symbols without look-alikes (0/O, 1/l/I): 16 characters carry about 93 bits.
TEMPORARY_ALPHABET = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
TEMPORARY_LENGTH = 16
ACCOUNT_TARGET = "PARENT_ACCOUNT"


def new_temporary_password() -> str:
    return "".join(secrets.choice(TEMPORARY_ALPHABET) for _ in range(TEMPORARY_LENGTH))


@dataclass(frozen=True, slots=True)
class Provisioned:
    account: User
    temporary_password: str
    expires_at: dt.datetime


@dataclass(frozen=True, slots=True)
class TemporaryPasswordIssued:
    temporary_password: str
    expires_at: dt.datetime


def _account_state(user: User) -> dict[str, object]:
    """Audit values: account state only, never the e-mail, name, or any password (R-14).

    Callers add the fields that changed with the ``"[changed]"`` marker (FR-073a).
    """
    return {
        "role": user.role.value,
        "status": user.status.value,
        "must_change_password": user.must_change_password,
    }


class BootstrapAdmin:
    """Create an administrator from the command line (``ogk admin create``)."""

    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def execute(self, *, email: str, display_name: str, password: str) -> uuid.UUID:
        ctx = self._ctx
        address = EmailAddress(email)
        name = validate_display_name(display_name)
        validate_new_password(password, email=address.value)
        password_hash = ctx.hasher.hash(password)

        def create(uow: UnitOfWork) -> uuid.UUID:
            users = ctx.users(uow)
            if users.email_taken(address):
                raise EmailAlreadyExists()
            admin = User.new(
                user_id=ctx.ids.new_id(),
                role=Role.ADMIN,
                email=address,
                display_name=name,
                password_hash=password_hash,
                temporary=False,
                created_by_user_id=None,
                now=ctx.clock.now(),
            )
            users.add(admin)
            return admin.id

        return ctx.uow.run(create)


class ProvisionParent:
    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def execute(self, audit: AuditContext, *, email: str, display_name: str) -> Provisioned:
        ctx = self._ctx
        address = EmailAddress(email)
        name = validate_display_name(display_name)
        temporary = new_temporary_password()
        password_hash = ctx.hasher.hash(temporary)

        def create(uow: UnitOfWork) -> User:
            users = ctx.users(uow)
            if users.email_taken(address):
                raise EmailAlreadyExists()
            parent = User.new(
                user_id=ctx.ids.new_id(),
                role=Role.PARENT,
                email=address,
                display_name=name,
                password_hash=password_hash,
                temporary=True,
                created_by_user_id=audit.actor_user_id,
                now=ctx.clock.now(),
            )
            users.add(parent)
            ctx.audit.record_admin_action(
                uow,
                audit,
                action="PARENT_PROVISIONED",
                target_type=ACCOUNT_TARGET,
                target_id=str(parent.id),
                previous_value=None,
                new_value={
                    **_account_state(parent),
                    "email": CHANGED,
                    "display_name": CHANGED,
                    "password": CHANGED,
                },
            )
            return parent

        parent = ctx.uow.run(create)
        return Provisioned(parent, temporary, parent.created_at + TEMPORARY_PASSWORD_TTL)


class ResetTemporaryPassword:
    """Issue a new 72-hour temporary password and end every session of the parent."""

    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def execute(self, audit: AuditContext, *, parent_id: uuid.UUID) -> TemporaryPasswordIssued:
        ctx = self._ctx
        temporary = new_temporary_password()
        password_hash = ctx.hasher.hash(temporary)

        def reset(uow: UnitOfWork) -> TemporaryPasswordIssued:
            users = ctx.users(uow)
            parent = users.get(parent_id)
            if parent is None or parent.role is not Role.PARENT:
                raise NotFound()
            before = _account_state(parent)
            now = ctx.clock.now()
            parent.reset_temporary_password(password_hash, now)
            users.save(parent)
            ctx.sessions(uow).revoke_all(parent.id, now)
            ctx.audit.record_admin_action(
                uow,
                audit,
                action="TEMP_PASSWORD_RESET",
                target_type=ACCOUNT_TARGET,
                target_id=str(parent.id),
                previous_value={**before, "password": CHANGED},
                new_value={**_account_state(parent), "password": CHANGED},
            )
            return TemporaryPasswordIssued(temporary, now + TEMPORARY_PASSWORD_TTL)

        return ctx.uow.run(reset)


class ListParents:
    """Account metadata of parents, in creation order (keyset pagination)."""

    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def execute(
        self, *, after: tuple[dt.datetime, uuid.UUID] | None, limit: int
    ) -> tuple[list[User], bool]:
        rows = self._ctx.uow.run(
            lambda uow: self._ctx.users(uow).page(Role.PARENT, after, limit + 1), write=False
        )
        return rows[:limit], len(rows) > limit


class GetProfile:
    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def execute(self, *, user_id: uuid.UUID) -> User:
        user = self._ctx.uow.run(lambda uow: self._ctx.users(uow).get(user_id), write=False)
        if user is None:
            raise NotFound()
        return user


class UpdateProfile:
    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def execute(self, audit: AuditContext, *, user_id: uuid.UUID, display_name: str) -> User:
        ctx = self._ctx
        name = validate_display_name(display_name)

        def rename(uow: UnitOfWork) -> User:
            users = ctx.users(uow)
            user = users.get(user_id)
            if user is None:
                raise NotFound()
            before = user.display_name
            user.rename(name, ctx.clock.now())
            if user.display_name == before:
                return user  # nothing changed, nothing to audit
            users.save(user)
            ctx.audit.record_household_change(
                uow,
                audit,
                parent_id=user.id,
                action="PROFILE_UPDATED",
                target_type="PARENT_ACCOUNT",
                target_id=user.id,
                previous_value={"display_name": CHANGED},
                new_value={"display_name": CHANGED},
            )
            return user

        return ctx.uow.run(rename)
