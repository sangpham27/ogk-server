"""``AuthenticateDevice``: the device behind an access token (T091; FR-020 - FR-022, R-10).

The principal comes from the token row and its device, never from request fields. Checks follow
R-10 so that the revocation list works (course brief F5): no matching ACCESS row is 401; an
expired row is 401 TOKEN_EXPIRED, even if it is also revoked; a revoked row, or a device that is
not ACTIVE, is 403 DEVICE_REVOKED. A DELETION_PENDING device is served only on the routes that
allow it (refresh, heartbeat, deletion instructions; FR-079a), elsewhere 403
DEVICE_DELETION_PENDING.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.domain.credentials import CredentialKind
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.domain.repositories import CredentialHolder
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import PermissionDenied, Unauthenticated


@dataclass(frozen=True, slots=True)
class DevicePrincipal:
    device_id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    expires_at: dt.datetime  # the access token's first invalid instant (WebSocket expiry, R-21)
    deletion_pending: bool = False  # the child was deleted: deletion-only mode (US8, R-92)


class AuthenticateDevice:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def execute(
        self, access_token: str, *, allow_deletion_pending: bool = False
    ) -> DevicePrincipal:
        ctx = self._ctx
        if not access_token:
            raise Unauthenticated()
        token_hash = ctx.token_hash(access_token)

        def find(uow: UnitOfWork) -> CredentialHolder | None:
            return ctx.credentials(uow).find_by_hash(token_hash)

        holder = ctx.uow.run(find, write=False)
        if holder is None or holder.credential.kind is not CredentialKind.ACCESS:
            raise Unauthenticated()
        if holder.credential.is_expired(ctx.clock.now()):
            raise Unauthenticated(
                code="TOKEN_EXPIRED", message="The access token has expired. Refresh it."
            )
        status = holder.device_status
        if holder.credential.revoked_at is not None or status in (
            DeviceStatus.REVOKED,
            DeviceStatus.REMOVED,
        ):
            raise PermissionDenied(
                code="DEVICE_REVOKED",
                message="This device was revoked. Enroll it again with a new pairing code.",
            )
        if status is DeviceStatus.DELETION_PENDING and not allow_deletion_pending:
            raise PermissionDenied(
                code="DEVICE_DELETION_PENDING", message="The child of this device is being deleted."
            )
        return DevicePrincipal(
            holder.credential.device_id,
            holder.parent_id,
            holder.child_id,
            holder.credential.expires_at,
            deletion_pending=status is DeviceStatus.DELETION_PENDING,
        )
