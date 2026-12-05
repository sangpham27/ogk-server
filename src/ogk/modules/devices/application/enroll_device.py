"""``EnrollDevice``: a computer joins a child with a pairing code (T091; FR-018 - FR-021).

US2.5 - US2.9. Enrollment is one write transaction: it finds the code, refuses a computer that is
already an ACTIVE device, registers the device with the consent copied from the code, consumes the
code with a conditional update (so one code enrolls one device, even under races, SC-002), and
issues an access and a refresh credential of one family. A refusal leaves the code unused.

Unknown, malformed, expired, used, and revoked codes all get the same 400 PAIRING_CODE_INVALID,
and the code is checked before the fingerprint, so a request without a valid code learns nothing
about enrolled computers. Attempts are limited to 10 per address in 10 minutes (US2.8). Success
and failure are security events; the household audit record ``DEVICE_ENROLLED`` (device as actor)
arrives with the device audit tasks (T287, T289).
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.domain.credentials import CredentialKind, DeviceCredential
from ogk.modules.devices.domain.device import Device, device_name
from ogk.modules.devices.domain.errors import DeviceAlreadyEnrolled
from ogk.modules.devices.domain.fingerprint import Fingerprint
from ogk.modules.devices.domain.pairing import PairingCode, PairingCodeInvalid
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.ratelimit import SlidingWindowRateLimiter
from ogk.shared.domain.errors import ClientAddressUnavailable, RateLimited

ENROLLMENT_LIMIT = 10
ENROLLMENT_WINDOW_SECONDS = 600


@dataclass(frozen=True, slots=True)
class Enrolled:
    device: Device
    access_token: str
    access_expires_at: dt.datetime
    refresh_token: str
    refresh_expires_at: dt.datetime
    server_time: dt.datetime


class EnrollDevice:
    def __init__(self, ctx: DevicesContext, limiter: SlidingWindowRateLimiter) -> None:
        self._ctx = ctx
        self._limiter = limiter

    def execute(
        self,
        *,
        pairing_code: str,
        fingerprint: str,
        name: str,
        agent_version: str,
        os_version: str,
        source_ip: str | None,
    ) -> Enrolled:
        ctx = self._ctx
        if not source_ip:
            raise ClientAddressUnavailable()
        decision = self._limiter.hit(source_ip)
        if not decision.allowed:
            self._event("RATE_LIMITED", source_ip, reason="ENROLLMENT")
            raise RateLimited(decision.retry_after_seconds)
        # Request validation first: it reveals nothing about codes or computers.
        name = device_name(name)
        fingerprint_hmac = ctx.fingerprint_hash(Fingerprint(fingerprint).value)
        try:
            code = PairingCode.parse(pairing_code)
            return ctx.uow.run(
                lambda uow: self._enroll(
                    uow, code, fingerprint_hmac, name, agent_version, os_version, source_ip
                )
            )
        except (PairingCodeInvalid, DeviceAlreadyEnrolled) as exc:
            self._event("ENROLLMENT_FAILED", source_ip, reason=exc.code)
            raise

    def _enroll(  # noqa: PLR0917 - one transaction over the request's fields
        self,
        uow: UnitOfWork,
        code: PairingCode,
        fingerprint_hmac: bytes,
        name: str,
        agent_version: str,
        os_version: str,
        source_ip: str,
    ) -> Enrolled:
        ctx = self._ctx
        now = ctx.clock.now()
        issued = ctx.codes(uow).find_by_hash(ctx.code_hash(code.value))
        if issued is None or not issued.is_usable(now):
            raise PairingCodeInvalid()
        devices = ctx.devices(uow)
        if devices.has_active_fingerprint(fingerprint_hmac):
            raise DeviceAlreadyEnrolled()
        device = Device.enroll(
            device_id=ctx.ids.new_id(),
            code=issued,
            fingerprint_hmac=fingerprint_hmac,
            name=name,
            agent_version=agent_version,
            os_version=os_version,
            now=now,
        )
        devices.add(device)
        if not ctx.codes(uow).mark_consumed(issued.consume(now, device.id)):
            raise PairingCodeInvalid()  # another enrollment used it first; this one rolls back
        family = ctx.ids.new_id()
        access, access_cred = self._credential(uow, device.id, CredentialKind.ACCESS, family, now)
        refresh, refresh_cred = self._credential(
            uow, device.id, CredentialKind.REFRESH, family, now
        )
        ctx.audit.record_security_event(
            uow,
            event_type="ENROLLMENT_SUCCEEDED",
            user_id=device.parent_id,
            device_id=device.id,
            source_ip=source_ip,
            reason_code=None,
        )
        return Enrolled(
            device=device,
            access_token=access,
            access_expires_at=access_cred.expires_at,
            refresh_token=refresh,
            refresh_expires_at=refresh_cred.expires_at,
            server_time=now,
        )

    def _credential(
        self,
        uow: UnitOfWork,
        device_id: uuid.UUID,
        kind: CredentialKind,
        family: uuid.UUID,
        now: dt.datetime,
    ) -> tuple[str, DeviceCredential]:
        ctx = self._ctx
        token = ctx.new_token()
        credential = DeviceCredential.issue(
            credential_id=ctx.ids.new_id(),
            device_id=device_id,
            kind=kind,
            token_hash=ctx.token_hash(token),
            family_id=family,
            now=now,
        )
        ctx.credentials(uow).add(credential)
        return token, credential

    def _event(self, event_type: str, source_ip: str, *, reason: str) -> None:
        ctx = self._ctx
        ctx.uow.run(
            lambda uow: ctx.audit.record_security_event(
                uow,
                event_type=event_type,
                user_id=None,
                device_id=None,
                source_ip=source_ip,
                reason_code=reason,
            )
        )
