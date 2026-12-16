"""WebSocket session use cases (tasks T122; US3.16; FR-099; research R-10, R-21;
websocket-protocol.md §3, §5.2, §6.1).

- ``AuthenticateSocket``: the upgrade's Bearer token, checked like a REST device call (401
  ``UNAUTHENTICATED`` or ``TOKEN_EXPIRED``, 403 ``DEVICE_REVOKED`` or ``DEVICE_DELETION_PENDING``;
  the endpoint answers each with HTTP 401 and no upgrade, as the protocol's handshake says).
- ``LatestRevision``: the ``hello`` revision, read like a heartbeat's (``revision_for_sync``, so a
  device whose cached document was signed under another key id is raised and fetches).
- ``RefreshSocket``: ``auth.refresh``; the new access token must be valid and of the same device,
  otherwise ``Unauthenticated`` (the endpoint closes with ``4401``).
"""

from __future__ import annotations

import datetime as dt
import uuid

from ogk.modules.device_gateway.application.context import AuthenticatedDevice, GatewayContext
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import DomainError, Unauthenticated


class AuthenticateSocket:
    def __init__(self, ctx: GatewayContext) -> None:
        self._ctx = ctx

    def execute(self, access_token: str) -> AuthenticatedDevice:
        return self._ctx.authenticate(access_token)


class LatestRevision:
    def __init__(self, ctx: GatewayContext) -> None:
        self._ctx = ctx

    def execute(self, device: AuthenticatedDevice) -> int:
        ctx = self._ctx

        def write(uow: UnitOfWork) -> int:
            if device.deletion_pending:  # no policy is offered; its own revision is echoed
                entry = ctx.directory.device(
                    uow, device.parent_id, device.device_id, include_deletion_pending=True
                )
                return (entry.applied_effective_revision if entry else None) or 0
            return ctx.policy_facts.revision_for_sync(
                uow, device_id=device.device_id, child_id=device.child_id
            )

        return ctx.uow.run(write)


class RefreshSocket:
    def __init__(self, ctx: GatewayContext) -> None:
        self._ctx = ctx

    def execute(self, device_id: uuid.UUID, access_token: str) -> dt.datetime:
        try:
            found = self._ctx.authenticate(access_token)
        except DomainError:
            raise Unauthenticated() from None
        if found.device_id != device_id:
            raise Unauthenticated()
        return found.expires_at
