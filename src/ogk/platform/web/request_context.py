"""Per-request context: request id and trusted client IP (research R-09, R-14 / finding C1)."""

from __future__ import annotations

import ipaddress
from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import Request

from ogk.shared.domain.audit_context import ActorRole, AuditContext
from ogk.shared.domain.errors import ClientAddressUnavailable


@dataclass(frozen=True, slots=True)
class RequestContext:
    request_id: str
    client_ip: str | None

    def audit_context(self, actor_user_id: object, actor_role: ActorRole) -> AuditContext:
        import uuid  # noqa: PLC0415 - avoids a module-level import used only here

        if actor_role != "SYSTEM" and not self.client_ip:
            # The change would be audited without its source address: refuse it before the
            # use case runs, so nothing is written (R-14; an address is never invented).
            raise ClientAddressUnavailable()
        user = (
            actor_user_id if isinstance(actor_user_id, uuid.UUID) or actor_user_id is None else None
        )
        return AuditContext(actor_user_id=user, actor_role=actor_role, source_ip=self.client_ip)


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
