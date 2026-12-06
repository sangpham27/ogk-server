"""Child-view tokens (T091, T092; FR-011, research R-10, R-11).

- ``IssueChildViewToken``: the agent service, authenticated by its device access token, obtains a
  15-minute token for the Tray UI; the device token never leaves the service. Only its hash is
  stored, as a ``CHILD_VIEW`` credential of the device, so revoking the device revokes it too.
- ``AuthenticateChildView``: a child-view token opens only ``/child-view/**``. Unknown, expired,
  revoked, or of a device that is not ACTIVE: 401 UNAUTHENTICATED, with nothing more said (the
  Tray UI simply asks the agent service for a new one).
- ``ChildViewQueries.me``: the child's own minimal profile and the current device.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.domain.credentials import CredentialKind, DeviceCredential
from ogk.modules.devices.domain.lifecycle import DeviceStatus
from ogk.modules.devices.domain.repositories import CredentialHolder
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound, Unauthenticated
from ogk.shared.domain.value_objects import ChildViewScope


@dataclass(frozen=True, slots=True)
class ChildViewToken:
    token: str
    expires_at: dt.datetime


@dataclass(frozen=True, slots=True)
class ChildViewIdentity:
    child_id: uuid.UUID
    device_id: uuid.UUID
    parent_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class ChildViewMe:
    child_id: uuid.UUID
    display_name: str
    device_id: uuid.UUID
    device_name: str
    time_zone: str


class IssueChildViewToken:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def execute(self, device_id: uuid.UUID) -> ChildViewToken:
        """``device_id`` comes from an authenticated device access token."""
        ctx = self._ctx
        token = ctx.new_token()

        def write(uow: UnitOfWork) -> DeviceCredential:
            credential = DeviceCredential.issue(
                credential_id=ctx.ids.new_id(),
                device_id=device_id,
                kind=CredentialKind.CHILD_VIEW,
                token_hash=ctx.token_hash(token),
                family_id=ctx.ids.new_id(),
                now=ctx.clock.now(),
            )
            ctx.credentials(uow).add(credential)
            return credential

        credential = ctx.uow.run(write)
        return ChildViewToken(token=token, expires_at=credential.expires_at)


class AuthenticateChildView:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def execute(self, token: str) -> ChildViewIdentity:
        ctx = self._ctx
        if not token:
            raise Unauthenticated()
        token_hash = ctx.token_hash(token)

        def find(uow: UnitOfWork) -> CredentialHolder | None:
            return ctx.credentials(uow).find_by_hash(token_hash)

        holder = ctx.uow.run(find, write=False)
        if (
            holder is None
            or holder.credential.kind is not CredentialKind.CHILD_VIEW
            or holder.credential.is_expired(ctx.clock.now())
            or holder.credential.revoked_at is not None
            or holder.device_status is not DeviceStatus.ACTIVE
        ):
            raise Unauthenticated()
        return ChildViewIdentity(
            child_id=holder.child_id,
            device_id=holder.credential.device_id,
            parent_id=holder.parent_id,
        )


class ChildViewQueries:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def me(self, principal: ChildViewIdentity) -> ChildViewMe:
        ctx = self._ctx
        scope = ChildViewScope(child_id=principal.child_id, device_id=principal.device_id)

        def read(uow: UnitOfWork) -> ChildViewMe | None:
            profile = ctx.children.profile_of(uow, scope, principal.child_id)
            device = ctx.devices(uow).get(principal.device_id)
            if profile is None or device is None:
                return None
            return ChildViewMe(
                child_id=principal.child_id,
                display_name=profile.display_name,
                device_id=device.id,
                device_name=device.name,
                time_zone=profile.time_zone,
            )

        found = ctx.uow.run(read, write=False)
        if found is None:
            raise NotFound()
        return found
