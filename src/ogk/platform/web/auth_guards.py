"""Principals and route-family guards (research R-08, R-10, R-11, R-28; FR-008).

Deny by default. Each route family accepts exactly one identity:

- session routes accept only the ``ogk_session`` cookie (parent or admin);
- device routes accept only a device ``Bearer`` access token;
- child-view routes accept only a child-view ``Bearer`` token.

Tokens are never read from the query string. The resolvers that validate credentials are provided
by the identity and devices modules and registered on ``app.state.principal_resolvers``.
"""

from __future__ import annotations

import enum
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from fastapi import Request

from ogk.platform.web.csrf import CSRF_HEADER, UNSAFE_METHODS, csrf_matches
from ogk.platform.web.errors import ApiError

SESSION_COOKIE = "ogk_session"
# Automatic requests (dashboard polling) send this header with the value "1": they are served but
# do not count as session activity for the idle timeout (FR-005, R-08). Other values are ignored.
BACKGROUND_HEADER = "X-OGK-Background"


class PrincipalKind(enum.Enum):
    SESSION = "session"
    DEVICE = "device"
    CHILD_VIEW = "child_view"


@dataclass(frozen=True, slots=True)
class SessionPrincipal:
    user_id: uuid.UUID
    session_id: uuid.UUID
    role: str  # "PARENT" | "ADMIN"
    csrf_token_hash: bytes
    must_change_password: bool


@dataclass(frozen=True, slots=True)
class DevicePrincipal:
    device_id: uuid.UUID
    child_id: uuid.UUID
    parent_id: uuid.UUID
    deletion_pending: bool = False
    """The child was deleted (US8, FR-079a): only routes that allow deletion-only mode see it."""


@dataclass(frozen=True, slots=True)
class ChildViewPrincipal:
    child_id: uuid.UUID
    device_id: uuid.UUID
    parent_id: uuid.UUID


class SessionResolver(Protocol):
    def resolve(self, credential: str, *, activity: bool = True) -> SessionPrincipal | None: ...


class DeviceResolver(Protocol):
    def resolve(
        self, credential: str, *, allow_deletion_pending: bool = False
    ) -> DevicePrincipal | None: ...


class ChildViewResolver(Protocol):
    def resolve(self, credential: str) -> ChildViewPrincipal | None: ...


@dataclass
class PrincipalResolvers:
    session: SessionResolver | None = None
    device: DeviceResolver | None = None
    child_view: ChildViewResolver | None = None


def unauthenticated() -> ApiError:
    return ApiError(401, "UNAUTHENTICATED", "Authentication is required.")


def _resolvers(request: Request) -> PrincipalResolvers:
    return getattr(request.app.state, "principal_resolvers", None) or PrincipalResolvers()


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def require_session(
    *roles: str, allow_password_change: bool = False
) -> Callable[[Request], SessionPrincipal]:
    allowed = frozenset(roles)

    def dependency(request: Request) -> SessionPrincipal:
        resolver = _resolvers(request).session
        cookie = request.cookies.get(SESSION_COOKIE)
        activity = request.headers.get(BACKGROUND_HEADER) != "1"
        principal = resolver.resolve(cookie, activity=activity) if (resolver and cookie) else None
        if principal is None:
            raise unauthenticated()
        if principal.role not in allowed:
            raise ApiError(403, "ROLE_NOT_PERMITTED", "This role may not perform the action.")
        if request.method in UNSAFE_METHODS and not csrf_matches(
            request.headers.get(CSRF_HEADER), principal.csrf_token_hash
        ):
            raise ApiError(403, "CSRF_FAILED", "The anti-forgery token is missing or invalid.")
        if principal.must_change_password and not allow_password_change:
            raise ApiError(403, "PASSWORD_CHANGE_REQUIRED", "Change the temporary password first.")
        return principal

    return dependency


def require_device(request: Request) -> DevicePrincipal:
    resolver = _resolvers(request).device
    token = _bearer(request)
    principal = resolver.resolve(token) if (resolver and token) else None
    if principal is None:
        raise unauthenticated()
    return principal


def require_device_or_deletion_pending(request: Request) -> DevicePrincipal:
    """A device route a deleted child's device may still call (US8, FR-079a, R-92): the
    heartbeat and the deletion confirmation. ``principal.deletion_pending`` tells which."""
    resolver = _resolvers(request).device
    token = _bearer(request)
    principal = (
        resolver.resolve(token, allow_deletion_pending=True) if (resolver and token) else None
    )
    if principal is None:
        raise unauthenticated()
    return principal


def require_child_view(request: Request) -> ChildViewPrincipal:
    resolver = _resolvers(request).child_view
    token = _bearer(request)
    principal = resolver.resolve(token) if (resolver and token) else None
    if principal is None:
        raise unauthenticated()
    return principal
