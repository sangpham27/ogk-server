"""Domain error hierarchy mapped to the uniform API error contract (research R-27).

Errors carry a machine code and safe details only; they never carry submitted values.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class DomainError(Exception):
    """Base error. ``code`` is UPPER_SNAKE; ``details`` holds field paths and safe context."""

    code: str = "DOMAIN_ERROR"
    message: str = "The request could not be completed."

    def __init__(
        self,
        code: str | None = None,
        message: str | None = None,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        self.code = code or type(self).code
        self.message = message or type(self).message
        self.details = details or []
        super().__init__(self.code)


class InvalidValue(DomainError):
    code = "VALIDATION_FAILED"
    message = "One or more values are invalid."

    def __init__(self, field: str, issue: str) -> None:
        super().__init__(details=[{"field": field, "issue": issue}])


class ValidationFailed(DomainError):
    code = "VALIDATION_FAILED"
    message = "One or more values are invalid."


class NotFound(DomainError):
    """Also used for resources of another household (existence hiding, NFR-004)."""

    code = "NOT_FOUND"
    message = "The resource was not found."

    def __init__(self, code: str | None = None) -> None:
        super().__init__(code=code)


class Conflict(DomainError):
    code = "CONFLICT"
    message = "The request conflicts with the current state of the resource."

    def __init__(
        self,
        code: str | None = None,
        message: str | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> None:
        details = [{"context": dict(context)}] if context else None
        super().__init__(code=code, message=message, details=details)


class Unauthenticated(DomainError):
    code = "UNAUTHENTICATED"
    message = "Authentication is required."


class PermissionDenied(DomainError):
    code = "FORBIDDEN"
    message = "The action is not permitted."


class RateLimited(DomainError):
    code = "RATE_LIMITED"
    message = "Too many requests. Retry later."

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__()
        self.retry_after_seconds = max(1, int(retry_after_seconds))


class ClientAddressUnavailable(DomainError):
    """A change that must be audited with its source address arrived without one (R-14).

    Raised before anything is written. It signals a server or proxy configuration problem, not a
    client fault, and an address is never invented to get past it (FR-073a).
    """

    code = "CLIENT_ADDRESS_UNAVAILABLE"
    message = "The client address could not be determined. Nothing was changed."
