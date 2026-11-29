"""Environment-specific transport policies (Constitution IX; research R-13, R-38).

- Local development: plaintext is served only to direct loopback clients.
- Staging behind a managed TLS edge: external requests are served for named hosts only.
- Production never uses these policies: ``ogk serve`` terminates TLS itself.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import uuid
from collections.abc import Sequence

from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger("ogk.transport")

LOOPBACK_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})
# A direct local client never sends these. Their presence means a proxy is in front, and the
# client address may have been rewritten from a header, so it cannot be trusted.
PROXY_HEADERS = frozenset(
    {
        b"forwarded",
        b"x-forwarded-for",
        b"x-forwarded-host",
        b"x-forwarded-port",
        b"x-forwarded-proto",
        b"x-real-ip",
        b"cf-connecting-ip",
        b"true-client-ip",
    }
)
WS_POLICY_VIOLATION = 1008
# One day, this host only: the staging domain is shared with other tenants.
HSTS_VALUE = b"max-age=86400"
# Platform health checks may use an internal Host. These return only a status word.
HOST_EXEMPT_PATHS = frozenset({"/api/v1/health/live", "/api/v1/health/ready"})
# The approved staging deployment scope (STG-4, STG-6): M0 health endpoints, plus the API
# documentation when it is explicitly enabled. Widening this needs a new approval.
STAGING_HEALTH_PATHS = HOST_EXEMPT_PATHS
STAGING_DOCS_PATHS = frozenset({"/api/v1/docs", "/api/v1/openapi.json", "/docs/oauth2-redirect"})


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _hostname(host_header: str) -> str:
    if host_header.startswith("["):
        return host_header[1:].partition("]")[0]
    return host_header.partition(":")[0].lower()


def _is_direct_loopback(scope: Scope) -> bool:
    client = scope.get("client")
    if not client or not is_loopback(client[0]):
        return False
    headers = dict(scope.get("headers", []))
    if PROXY_HEADERS.intersection(headers):
        return False
    return _hostname(headers.get(b"host", b"").decode("latin-1")) in LOOPBACK_HOSTNAMES


async def _refuse(scope: Scope, send: Send, status: int, code: str, message: str) -> None:
    log.warning("request refused", extra={"error_code": code})
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": WS_POLICY_VIOLATION})
        return
    request_id = str(uuid.uuid4())
    body = json.dumps(
        {"error": {"code": code, "message": message, "request_id": request_id}}
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"x-request-id", request_id.encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class LoopbackOnlyMiddleware:
    """Refuses every request that is not a direct connection from this machine.

    Used when the process cannot verify that transport is encrypted. All three must hold: a
    loopback peer, a loopback ``Host``, and no proxy headers.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or _is_direct_loopback(scope):
            await self.app(scope, receive, send)
            return
        await _refuse(
            scope,
            send,
            403,
            "TRANSPORT_NOT_ALLOWED",
            "This server entrypoint accepts local development requests only.",
        )


def _peer_class(scope: Scope) -> str:
    client = scope.get("client")
    if not client:
        return "none"
    try:
        address = ipaddress.ip_address(client[0])
    except ValueError:
        return "unknown"
    if address.is_loopback:
        return "loopback"
    return "private" if address.is_private else "public"


class ApprovedRoutesMiddleware:
    """Serves only an explicit list of HTTP paths, and no WebSockets.

    It decides per request, so a route registered at any time stays unreachable unless its path
    is approved.
    """

    def __init__(self, app: ASGIApp, *, paths: frozenset[str]) -> None:
        self.app = app
        self.paths = paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan" or (
            scope["type"] == "http" and scope.get("path") in self.paths
        ):
            await self.app(scope, receive, send)
            return
        await _refuse(scope, send, 404, "NOT_FOUND", "Resource not found.")


class ManagedEdgeMiddleware:
    """Staging policy behind a platform that terminates TLS.

    The application cannot verify the client's TLS connection; that is the platform's guarantee.
    Request headers are therefore used only to **refuse**, never to grant:

    - a request the edge reports as plaintext (``X-Forwarded-Proto: http``) is refused;
    - the ``Host`` header must name a configured host (health checks excepted). Forwarded host
      headers are ignored.

    Authentication, CSRF, and CORS are unaffected and still apply to every route. The first
    request logs which proxy headers the platform sends (names only), so its behaviour can be
    checked after deployment.
    """

    def __init__(self, app: ASGIApp, *, allowed_hosts: Sequence[str]) -> None:
        self.app = app
        self.allowed_hosts = frozenset(allowed_hosts)
        self._observed = False
        self._trusts_everyone = os.environ.get("FORWARDED_ALLOW_IPS", "").strip() == "*"
        self._warned = False

    def _observe(self, scope: Scope, headers: dict[bytes, bytes]) -> None:
        if self._observed:
            return
        self._observed = True
        names = sorted(n.decode() for n in PROXY_HEADERS.intersection(headers))
        log.info(
            "transport observed",
            extra={
                "event": "transport_observed",
                "details": {
                    "proxy_headers": names,
                    "peer": _peer_class(scope),
                    "scheme": scope.get("scheme"),
                },
            },
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan" and self._trusts_everyone and not self._warned:
            self._warned = True

            async def send_and_warn(message: Message) -> None:
                if message["type"] == "lifespan.startup.complete":
                    log.warning(
                        "the server trusts forwarded headers from any address; "
                        "client IP addresses are unverified",
                        extra={"event": "client_ip_unverified"},
                    )
                await send(message)

            await self.app(scope, receive, send_and_warn)
            return
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        self._observe(scope, headers)
        reported = headers.get(b"x-forwarded-proto", b"").split(b",")[0].strip().lower()
        if reported in (b"http", b"ws"):
            await _refuse(scope, send, 403, "TRANSPORT_NOT_ALLOWED", "HTTPS is required.")
            return
        host = _hostname(headers.get(b"host", b"").decode("latin-1"))
        if host not in self.allowed_hosts and scope.get("path") not in HOST_EXEMPT_PATHS:
            await _refuse(scope, send, 400, "HOST_NOT_ALLOWED", "This host is not served.")
            return

        async def send_with_hsts(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append((b"strict-transport-security", HSTS_VALUE))
            await send(message)

        await self.app(scope, receive, send_with_hsts)
