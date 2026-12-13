"""``RefreshDeviceTokens``: rotate a device's refresh token (T092; FR-020 - FR-022, research R-10).

Checks, in order:

1. The token must be a known refresh token, else 401 REFRESH_INVALID.
2. At most 30 refreshes per device in 10 minutes (429 RATE_LIMITED); the device comes from the
   token row, never from the request.
3. An expired token is 401 REFRESH_INVALID, even if it is also revoked (revocation list).
4. Binding: the request's ``device_id`` and fingerprint must match the token's device. A mismatch
   is 401 REFRESH_INVALID with a ``DEVICE_REFRESH_INVALID`` event and changes nothing else: a
   mismatch alone does not show that the token was stolen, and someone holding only an old token
   cannot get the device revoked.
5. A revoked token, or a REVOKED or REMOVED device, is 403 DEVICE_REVOKED. A DELETION_PENDING
   device is still served (FR-079a).
6. An unused token is rotated: a new pair of the same family, and the old row records the time,
   the ``Idempotency-Key`` and the successor.
7. A used token is accepted again only for the grace re-issue (same key, within 60 s, successor
   unused): the unused successor pair is revoked and a fresh pair issued. Any other repeat is
   reuse: every credential of the device is revoked, an ACTIVE device becomes REVOKED, a
   ``DEVICE_REFRESH_REUSE`` event is recorded, and the answer is 401 REFRESH_REUSED. The
   revocation is audited with the device as actor, the request's address when one is resolvable,
   and origin ``refresh-reuse`` (constitution 1.1.0, R-39). It is never refused for lack of an
   address: revocation protects the child. The route supplies that context through
   ``RequestContext.device_audit_context`` (``reuse_audit``), the one implementation of the rule;
   this use case only gives it the revocation time and checks it names the revoked device.

Refusals that record something commit first and are raised afterwards.
"""

from __future__ import annotations

import datetime as dt
import hmac
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.application.manage_devices import (
    deactivate_after_commit,
    deactivate_in_transaction,
)
from ogk.modules.devices.domain.credentials import CredentialKind, DeviceCredential
from ogk.modules.devices.domain.fingerprint import Fingerprint
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.domain.repositories import CredentialHolder
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.ratelimit import SlidingWindowRateLimiter
from ogk.shared.domain.audit_context import REFRESH_REUSE, AuditContext
from ogk.shared.domain.errors import DomainError, PermissionDenied, RateLimited, Unauthenticated

REFRESH_LIMIT = 30
REFRESH_WINDOW_SECONDS = 600
# The refresh-reuse audit context for a revocation at the given time (built by the route).
ReuseAudit = Callable[[uuid.UUID, dt.datetime], AuditContext]


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    access_expires_at: dt.datetime
    refresh_token: str
    refresh_expires_at: dt.datetime
    server_time: dt.datetime


@dataclass(frozen=True, slots=True)
class IssuedPair:
    tokens: TokenPair
    refresh: DeviceCredential


def issue_pair(
    ctx: DevicesContext,
    uow: UnitOfWork,
    *,
    device_id: uuid.UUID,
    family_id: uuid.UUID,
    now: dt.datetime,
) -> IssuedPair:
    """A new access and refresh token of one family; only their hashes are stored.

    The access row names its refresh row (``issued_with_id``), so the pair can be revoked
    exactly, whatever else was issued at the same instant.
    """
    access_id, refresh_id = ctx.ids.new_id(), ctx.ids.new_id()
    access, refresh = ctx.new_token(), ctx.new_token()
    refresh_credential = DeviceCredential.issue(
        credential_id=refresh_id,
        device_id=device_id,
        kind=CredentialKind.REFRESH,
        token_hash=ctx.token_hash(refresh),
        family_id=family_id,
        now=now,
    )
    access_credential = DeviceCredential.issue(
        credential_id=access_id,
        device_id=device_id,
        kind=CredentialKind.ACCESS,
        token_hash=ctx.token_hash(access),
        family_id=family_id,
        now=now,
        issued_with_id=refresh_id,
    )
    credentials = ctx.credentials(uow)
    credentials.add(refresh_credential)  # first: the access row refers to it
    credentials.add(access_credential)
    return IssuedPair(
        tokens=TokenPair(
            access_token=access,
            access_expires_at=access_credential.expires_at,
            refresh_token=refresh,
            refresh_expires_at=refresh_credential.expires_at,
            server_time=now,
        ),
        refresh=refresh_credential,
    )


def refresh_invalid() -> Unauthenticated:
    return Unauthenticated(
        code="REFRESH_INVALID",
        message="The refresh token is not valid for this device. Enroll it again if this persists.",
    )


def refresh_reused() -> Unauthenticated:
    return Unauthenticated(
        code="REFRESH_REUSED",
        message="This refresh token was already used. The device was revoked; enroll it again.",
    )


def device_revoked() -> PermissionDenied:
    return PermissionDenied(
        code="DEVICE_REVOKED",
        message="This device was revoked. Enroll it again with a new pairing code.",
    )


class RefreshDeviceTokens:
    def __init__(self, ctx: DevicesContext, limiter: SlidingWindowRateLimiter) -> None:
        self._ctx = ctx
        self._limiter = limiter

    def execute(
        self,
        *,
        device_id: uuid.UUID,
        refresh_token: str,
        fingerprint: str,
        idempotency_key: str | None,
        source_ip: str | None,
        reuse_audit: ReuseAudit,
    ) -> TokenPair:
        ctx = self._ctx
        fingerprint_hmac = ctx.fingerprint_hash(Fingerprint(fingerprint).value)
        token_hash = ctx.token_hash(refresh_token)
        holder = ctx.uow.run(lambda uow: ctx.credentials(uow).find_by_hash(token_hash), write=False)
        if holder is None or holder.credential.kind is not CredentialKind.REFRESH:
            raise refresh_invalid()
        decision = self._limiter.hit(f"refresh:{holder.credential.device_id}")
        if not decision.allowed:
            ctx.uow.run(
                lambda uow: self._event(
                    uow, "RATE_LIMITED", holder, source_ip, reason="DEVICE_REFRESH"
                )
            )
            raise RateLimited(decision.retry_after_seconds)
        outcome = ctx.uow.run(
            lambda uow: self._refresh(
                uow,
                token_hash,
                device_id,
                fingerprint_hmac,
                idempotency_key,
                (source_ip, reuse_audit),
            )
        )
        if isinstance(outcome, DomainError):
            raise outcome
        return outcome

    def _refresh(  # noqa: PLR0917 - one transaction over the request's fields
        self,
        uow: UnitOfWork,
        token_hash: bytes,
        device_id: uuid.UUID,
        fingerprint_hmac: bytes,
        key: str | None,
        request: tuple[str | None, ReuseAudit],
    ) -> TokenPair | DomainError:
        ctx = self._ctx
        source_ip, reuse_audit = request
        now = ctx.clock.now()
        credentials = ctx.credentials(uow)
        holder = credentials.find_by_hash(token_hash)  # again, under the write lock
        if holder is None or holder.credential.kind is not CredentialKind.REFRESH:
            return refresh_invalid()
        refusal = self._refusal(uow, holder, now, device_id, fingerprint_hmac, source_ip)
        if refusal is not None:
            return refusal
        old = holder.credential
        if not old.is_used:
            pair = issue_pair(ctx, uow, device_id=old.device_id, family_id=old.family_id, now=now)
            credentials.save_rotation(old.rotate(now, key=key, successor_id=pair.refresh.id))
            return pair.tokens
        successor = None if old.replaced_by_id is None else credentials.get(old.replaced_by_id)
        if successor is not None and old.allows_grace_reissue(now, key=key, successor=successor):
            credentials.revoke_pair(successor, now)
            pair = issue_pair(ctx, uow, device_id=old.device_id, family_id=old.family_id, now=now)
            credentials.save_rotation(old.reissued(pair.refresh.id))
            return pair.tokens
        self._revoke_after_reuse(uow, holder, now, (source_ip, reuse_audit))
        return refresh_reused()

    def _refusal(  # noqa: PLR0917 - the checks of steps 3 to 5, in order
        self,
        uow: UnitOfWork,
        holder: CredentialHolder,
        now: dt.datetime,
        device_id: uuid.UUID,
        fingerprint_hmac: bytes,
        source_ip: str | None,
    ) -> DomainError | None:
        if holder.credential.is_expired(now):
            return refresh_invalid()
        mismatch = _binding_mismatch(holder, device_id, fingerprint_hmac)
        if mismatch is not None:
            self._event(uow, "DEVICE_REFRESH_INVALID", holder, source_ip, reason=mismatch)
            return refresh_invalid()
        if holder.credential.revoked_at is not None or holder.device_status in (
            DeviceStatus.REVOKED,
            DeviceStatus.REMOVED,
        ):
            return device_revoked()
        return None

    def _revoke_after_reuse(
        self,
        uow: UnitOfWork,
        holder: CredentialHolder,
        now: dt.datetime,
        request: tuple[str | None, ReuseAudit],
    ) -> None:
        ctx = self._ctx
        source_ip, reuse_audit = request
        ctx.credentials(uow).revoke_all(holder.credential.device_id, now)
        devices = ctx.devices(uow)
        device = devices.get(holder.credential.device_id)
        if device is not None and device.status is DeviceStatus.ACTIVE:
            devices.save(device.revoke(now))
            deactivate_in_transaction(ctx, uow, device.id, "DEVICE_REVOKED")
            audit = reuse_audit(device.id, now)
            if (audit.actor_role, audit.actor_device_id, audit.origin) != (
                "DEVICE",
                device.id,
                REFRESH_REUSE,
            ):
                raise ValueError("the reuse revocation is audited as the revoked device")
            ctx.audit.record_household_change(
                uow,
                audit,
                parent_id=device.parent_id,
                action="DEVICE_REVOKED",
                target_type="DEVICE",
                target_id=device.id,
                previous_value={"status": DeviceStatus.ACTIVE.value},
                new_value={"status": DeviceStatus.REVOKED.value},
            )
        self._event(uow, "DEVICE_REFRESH_REUSE", holder, source_ip, reason=None)
        deactivate_after_commit(ctx, uow, holder.credential.device_id)

    def _event(
        self,
        uow: UnitOfWork,
        event_type: str,
        holder: CredentialHolder,
        source_ip: str | None,
        *,
        reason: str | None,
    ) -> None:
        self._ctx.audit.record_security_event(
            uow,
            event_type=event_type,
            user_id=holder.parent_id,
            device_id=holder.credential.device_id,
            source_ip=source_ip,
            reason_code=reason,
        )


def _binding_mismatch(
    holder: CredentialHolder, device_id: uuid.UUID, fingerprint_hmac: bytes
) -> str | None:
    if holder.credential.device_id != device_id:
        return "DEVICE_MISMATCH"
    if not hmac.compare_digest(holder.fingerprint_hmac, fingerprint_hmac):
        return "FINGERPRINT_MISMATCH"
    return None
