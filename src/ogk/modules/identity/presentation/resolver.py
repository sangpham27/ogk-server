"""The session ``PrincipalResolver`` (R-08): turns an ``ogk_session`` cookie into a principal."""

from __future__ import annotations

from ogk.modules.identity.application.services import IdentityServices
from ogk.platform.web.auth_guards import SessionPrincipal


class SessionCookieResolver:
    def __init__(self, services: IdentityServices) -> None:
        self._services = services

    def resolve(self, credential: str, *, activity: bool = True) -> SessionPrincipal | None:
        active = self._services.resolve_session.execute(credential, activity=activity)
        if active is None:
            return None
        return SessionPrincipal(
            user_id=active.user_id,
            session_id=active.session_id,
            role=active.role.value,
            csrf_token_hash=active.csrf_token_hash,
            must_change_password=active.must_change_password,
        )
