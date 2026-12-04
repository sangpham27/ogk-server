"""Uniform error contract: ``{"error": {code, message, request_id, details}}`` (Constitution IV).

Submitted values, stack traces, SQL, and implementation details never reach the client.
"""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ogk.platform.db.uow import DatabaseBusy
from ogk.shared.domain.errors import (
    ClientAddressUnavailable,
    Conflict,
    DomainError,
    InvalidValue,
    NotFound,
    PermissionDenied,
    RateLimited,
    Unauthenticated,
    ValidationFailed,
)

log = logging.getLogger("ogk.web")

STATUS_BY_TYPE: tuple[tuple[type[DomainError], int], ...] = (
    (NotFound, 404),
    (Conflict, 409),
    (InvalidValue, 422),
    (ValidationFailed, 422),
    (Unauthenticated, 401),
    (PermissionDenied, 403),
    (RateLimited, 429),
    (ClientAddressUnavailable, 503),
)
HTTP_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    413: "PAYLOAD_TOO_LARGE",
    415: "UNSUPPORTED_MEDIA_TYPE",
    429: "RATE_LIMITED",
}


class ApiError(DomainError):
    """An error raised by the web layer with an explicit HTTP status."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(code=code, message=message, details=details)
        self.status = status
        self.headers = headers or {}


def request_id_of(request: Request) -> str:
    return str(getattr(request.state, "request_id", "") or "unknown")


def error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    *,
    details: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {"code": code, "message": message, "request_id": request_id_of(request)}
    if details:
        body["details"] = details
    # X-Request-ID is added to every response by RequestContextMiddleware.
    return JSONResponse({"error": body}, status_code=status, headers=headers)


def _status_for(exc: DomainError) -> int:
    if isinstance(exc, ApiError):
        return exc.status
    for kind, status in STATUS_BY_TYPE:
        if isinstance(exc, kind):
            return status
    return 400


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def _domain(request: Request, exc: DomainError) -> JSONResponse:
        headers = dict(getattr(exc, "headers", {}) or {})
        if isinstance(exc, RateLimited):
            headers["Retry-After"] = str(exc.retry_after_seconds)
        return error_response(
            request,
            _status_for(exc),
            exc.code,
            exc.message,
            details=exc.details,
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = []
        for err in exc.errors():
            loc = [
                str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path", "header")
            ]
            details.append(
                {"field": ".".join(loc) or "body", "issue": str(err.get("type", "invalid")).upper()}
            )
        return error_response(
            request, 422, "VALIDATION_FAILED", "One or more values are invalid.", details=details
        )

    @app.exception_handler(DatabaseBusy)
    async def _busy(request: Request, _exc: DatabaseBusy) -> JSONResponse:
        return error_response(
            request,
            503,
            "DATABASE_BUSY",
            "The service is busy. Retry shortly.",
            headers={"Retry-After": "1"},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = HTTP_CODES.get(exc.status_code, "HTTP_ERROR")
        message = (
            "The resource was not found."
            if exc.status_code == HTTPStatus.NOT_FOUND
            else "The request was rejected."
        )
        return error_response(request, exc.status_code, code, message)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.error(
            "unhandled error",
            exc_info=exc,
            extra={"request_id": request_id_of(request), "error_code": "INTERNAL"},
        )
        return error_response(request, 500, "INTERNAL", "An internal error occurred.")
