"""Identity HTTP routes: ``/auth/*``, ``/parents/me``, and ``/admin/parents`` (T070; R-08).

Routers are built here and registered only by the composition root (``ogk.bootstrap``).
Handlers are synchronous, so FastAPI runs them in the thread pool next to the blocking database.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from ogk.modules.identity.application.services import IdentityServices
from ogk.modules.identity.domain.model import User
from ogk.modules.identity.presentation.responses import (
    ParentAccount,
    ParentAccountPage,
    ParentProfile,
    ParentProvisioned,
    SessionInfo,
    TemporaryPassword,
)
from ogk.platform.web.auth_guards import SESSION_COOKIE, SessionPrincipal, require_session
from ogk.platform.web.pagination import DEFAULT_LIMIT, Cursor, CursorCodec, InvalidCursor, Limit
from ogk.platform.web.request_context import RequestContext, get_request_context
from ogk.platform.web.timestamps import api_timestamp, optional_timestamp

COOKIE_PATH = "/api"
COOKIE_MAX_AGE = 12 * 60 * 60

AnySession = Annotated[
    SessionPrincipal, Depends(require_session("PARENT", "ADMIN", allow_password_change=True))
]
ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]
AdminSession = Annotated[SessionPrincipal, Depends(require_session("ADMIN"))]
Context = Annotated[RequestContext, Depends(get_request_context)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(Strict):
    email: str = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)


class PasswordChangeRequest(Strict):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


class ProfileUpdate(Strict):
    display_name: str = Field(min_length=1, max_length=64)


class ParentProvisionRequest(Strict):
    email: str = Field(max_length=254)
    display_name: str = Field(min_length=1, max_length=64)


def _session_info(
    user_id: uuid.UUID, role: str, csrf: str, expires: dt.datetime, must_change: bool
) -> SessionInfo:
    return SessionInfo.model_validate(
        {
            "user_id": user_id,
            "role": role,
            "csrf_token": csrf,
            "expires_at": api_timestamp(expires),
            "must_change_password": must_change,
        }
    )


def _profile(user: User) -> ParentProfile:
    return ParentProfile(id=user.id, email=user.email.value, display_name=user.display_name)


def _account(user: User) -> ParentAccount:
    """Account metadata only; never household data (contract ``ParentAccount``)."""
    return ParentAccount.model_validate(
        {
            "id": user.id,
            "email": user.email.value,
            "display_name": user.display_name,
            "status": user.status.value,
            "must_change_password": user.must_change_password,
            "locked_until": optional_timestamp(user.locked_until),
            "created_at": api_timestamp(user.created_at),
        }
    )


def build_auth_router(services: IdentityServices) -> APIRouter:
    router = APIRouter(tags=["auth"])

    @router.post("/auth/login")
    def login(body: LoginRequest, response: Response, context: Context) -> SessionInfo:
        result = services.login.execute(
            email=body.email, password=body.password, source_ip=context.client_ip
        )
        response.set_cookie(
            SESSION_COOKIE,
            result.session_token,
            max_age=COOKIE_MAX_AGE,
            path=COOKIE_PATH,
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return _session_info(
            result.user_id,
            result.role.value,
            result.csrf_token,
            result.expires_at,
            result.must_change_password,
        )

    @router.post("/auth/logout", status_code=204)
    def logout(principal: AnySession, context: Context) -> Response:
        services.logout.execute(session_id=principal.session_id, source_ip=context.client_ip)
        response = Response(status_code=204)
        response.delete_cookie(
            SESSION_COOKIE, path=COOKIE_PATH, secure=True, httponly=True, samesite="lax"
        )
        return response

    @router.get("/auth/session")
    def get_session(principal: AnySession) -> SessionInfo:
        view = services.get_session.execute(session_id=principal.session_id)
        return _session_info(
            view.user_id,
            view.role.value,
            view.csrf_token,
            view.expires_at,
            view.must_change_password,
        )

    @router.post("/auth/password", status_code=204)
    def change_password(
        body: PasswordChangeRequest, principal: AnySession, context: Context
    ) -> Response:
        services.change_password.execute(
            user_id=principal.user_id,
            session_id=principal.session_id,
            current_password=body.current_password,
            new_password=body.new_password,
            source_ip=context.client_ip,
        )
        return Response(status_code=204)

    @router.get("/parents/me", tags=["parents"])
    def get_me(principal: ParentSession) -> ParentProfile:
        return _profile(services.get_profile.execute(user_id=principal.user_id))

    @router.patch("/parents/me", tags=["parents"])
    def update_me(body: ProfileUpdate, principal: ParentSession, context: Context) -> ParentProfile:
        user = services.update_profile.execute(
            context.audit_context(principal.user_id, "PARENT"),
            user_id=principal.user_id,
            display_name=body.display_name,
        )
        return _profile(user)

    return router


def build_admin_router(services: IdentityServices, cursors: CursorCodec) -> APIRouter:
    router = APIRouter(prefix="/admin", tags=["admin"])

    @router.post("/parents", status_code=201)
    def create_parent(
        body: ParentProvisionRequest, principal: AdminSession, context: Context
    ) -> ParentProvisioned:
        # Idempotency-Key is deliberately ignored here (R-31).
        audit = context.audit_context(principal.user_id, "ADMIN")
        provisioned = services.provision_parent.execute(
            audit, email=body.email, display_name=body.display_name
        )
        return ParentProvisioned.model_validate(
            {
                **_account(provisioned.account).model_dump(),
                "temporary_password": provisioned.temporary_password,
                "temporary_password_expires_at": api_timestamp(provisioned.expires_at),
            }
        )

    @router.get("/parents")
    def list_parents(
        _admin: AdminSession, limit: Limit = DEFAULT_LIMIT, cursor: Cursor = None
    ) -> ParentAccountPage:
        after = _decode_position(cursors, cursor)
        users, more = services.list_parents.execute(after=after, limit=limit)
        next_cursor = (
            cursors.encode({"c": users[-1].created_at.isoformat(), "i": str(users[-1].id)})
            if more and users
            else None
        )
        return ParentAccountPage.model_validate(
            {"items": [_account(u) for u in users], "next_cursor": next_cursor}
        )

    @router.post("/parents/{parent_id}/temporary-password")
    def reset_temporary_password(
        parent_id: uuid.UUID, principal: AdminSession, context: Context
    ) -> TemporaryPassword:
        audit = context.audit_context(principal.user_id, "ADMIN")
        issued = services.reset_temporary_password.execute(audit, parent_id=parent_id)
        return TemporaryPassword(
            temporary_password=issued.temporary_password,
            expires_at=api_timestamp(issued.expires_at),
        )

    return router


def _decode_position(
    cursors: CursorCodec, cursor: str | None
) -> tuple[dt.datetime, uuid.UUID] | None:
    if cursor is None:
        return None
    position = cursors.decode(cursor)
    try:
        return dt.datetime.fromisoformat(position["c"]), uuid.UUID(position["i"])
    except (KeyError, TypeError, ValueError):
        raise InvalidCursor() from None
