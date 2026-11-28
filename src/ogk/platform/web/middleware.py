"""ASGI middleware for request IDs, trusted client IPs, logs, and body limits (research R-15)."""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ogk.platform.web.request_context import resolve_client_ip

log = logging.getLogger("ogk.request")
SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
DEFAULT_MAX_BODY = 1024 * 1024  # 1 MiB (TA-06)


class _BodyTooLarge(Exception):
    pass


class RequestContextMiddleware:
    """Assigns a request id, resolves the client IP, enforces the body limit, and logs one line.

    The log line carries method, path (never the query string), status, and duration.
    """

    def __init__(
        self, app: ASGIApp, *, trusted_proxies: Sequence[str], max_body_bytes: int
    ) -> None:
        self.app = app
        self.trusted = list(trusted_proxies)
        self.max_body = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])
        }
        incoming = headers.get("x-request-id", "")
        request_id = incoming if SAFE_REQUEST_ID.match(incoming) else str(uuid.uuid4())
        client = scope.get("client")
        peer = client[0] if client is not None else None
        state: dict[str, Any] = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["client_ip"] = resolve_client_ip(peer, headers.get("x-forwarded-for"), self.trusted)

        if scope["type"] == "websocket":
            await self.app(scope, receive, send)
            return

        declared = headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > self.max_body:
            await self._reject_too_large(send, request_id)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body:
                    raise _BodyTooLarge
            return message

        status_holder = {"status": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
            await send(message)

        started = time.perf_counter()
        try:
            await self.app(scope, limited_receive, send_wrapper)
        except _BodyTooLarge:
            status_holder["status"] = 413
            await self._reject_too_large(send, request_id)
        finally:
            log.info(
                "request",
                extra={
                    "request_id": request_id,
                    "method": scope.get("method"),
                    "path": scope.get("path"),
                    "status": status_holder["status"],
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )

    @staticmethod
    async def _reject_too_large(send: Send, request_id: str) -> None:
        body = json.dumps(
            {
                "error": {
                    "code": "PAYLOAD_TOO_LARGE",
                    "message": "The request body is too large.",
                    "request_id": request_id,
                }
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"x-request-id", request_id.encode()),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


def install_middleware(
    app: FastAPI, *, trusted_proxies: Sequence[str], max_body_bytes: int = DEFAULT_MAX_BODY
) -> None:
    app.add_middleware(
        RequestContextMiddleware,
        trusted_proxies=list(trusted_proxies),
        max_body_bytes=max_body_bytes,
    )
