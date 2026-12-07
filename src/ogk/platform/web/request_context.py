"""Per-request context: request id and trusted client IP (research R-09, R-14, R-39; finding C1).

A request never produces a ``SYSTEM`` context (constitution 1.1.0 XII). Without a resolvable
client address every audited write is refused with 503 CLIENT_ADDRESS_UNAVAILABLE before it runs,
except the refresh-reuse revocation, which is recorded as the device without an address.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import Request

from ogk.shared.domain.audit_context import REFRESH_REUSE, AuditContext, UserRole
from ogk.shared.domain.errors import ClientAddressUnavailable


@dataclass(frozen=True, slots=True)
class RequestContext:
    request_id: str
    client_ip: str | None

    def audit_context(self, actor_user_id: object, actor_role: UserRole) -> AuditContext:
        """The requesting parent or administrator."""
        if actor_role not in {"PARENT", "ADMIN"}:
            raise ValueError(
                f"a request never produces a {actor_role} context here; SYSTEM is never"
                " request-triggered and devices use device_audit_context"
            )
        if not self.client_ip:
            # The change would be audited without its source address: refuse it before the
            # use case runs, so nothing is written (R-14; an address is never invented).
            raise ClientAddressUnavailable()
        user = (
            actor_user_id if isinstance(actor_user_id, uuid.UUID) or actor_user_id is None else None
        )
        return AuditContext(actor_user_id=user, actor_role=actor_role, source_ip=self.client_ip)

    def device_audit_context(
        self,
        device_id: uuid.UUID,
        *,
        origin: str | None = None,
        run_at: dt.datetime | None = None,
    ) -> AuditContext:
        """The requesting device. Only the refresh-reuse revocation goes ahead without an address:
        revocation protects the child, so it is never refused for lack of one (R-39)."""
        if not self.client_ip and origin != REFRESH_REUSE:
            raise ClientAddressUnavailable()
        return AuditContext.device(device_id, self.client_ip, origin=origin, run_at=run_at)


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def resolve_client_ip(
    peer: str | None, forwarded_for: str | None, trusted_proxies: Sequence[str]
) -> str | None:
    """Return the client IP; ``X-Forwarded-For`` is honored only from trusted proxies.

    The rightmost forwarded address that is not itself a trusted proxy is the client. Malformed
    headers fall back to the peer address. Nothing is ever invented: no peer gives ``None``.
    """
    if peer is None:
        return None
    trusted = set(trusted_proxies)
    if peer not in trusted or not forwarded_for:
        return peer
    hops = [h.strip() for h in forwarded_for.split(",") if h.strip()]
    if not hops or not all(_is_ip(h) for h in hops):
        return peer
    for hop in reversed(hops):
        if hop not in trusted:
            return hop
    return peer


def get_request_context(request: Request) -> RequestContext:
    return RequestContext(
        request_id=str(getattr(request.state, "request_id", "unknown")),
        client_ip=getattr(request.state, "client_ip", None),
    )
