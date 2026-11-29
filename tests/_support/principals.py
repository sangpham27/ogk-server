"""Principal factories for guard, authorization, and API tests (tasks T050)."""

from __future__ import annotations

import uuid

from ogk.platform.security.tokens import TokenGenerator
from ogk.platform.web.auth_guards import ChildViewPrincipal, DevicePrincipal, SessionPrincipal

CSRF_TOKEN = "test-csrf-token"


def session_principal(
    role: str = "PARENT",
    *,
    user_id: uuid.UUID | None = None,
    must_change_password: bool = False,
    csrf_token: str = CSRF_TOKEN,
) -> SessionPrincipal:
    return SessionPrincipal(
        user_id=user_id or uuid.uuid4(),
        session_id=uuid.uuid4(),
        role=role,
        csrf_token_hash=TokenGenerator.hash_token(csrf_token),
        must_change_password=must_change_password,
    )


def device_principal(
    *, parent_id: uuid.UUID | None = None, child_id: uuid.UUID | None = None
) -> DevicePrincipal:
    return DevicePrincipal(
        device_id=uuid.uuid4(),
        child_id=child_id or uuid.uuid4(),
        parent_id=parent_id or uuid.uuid4(),
    )


def child_view_principal(
    *, parent_id: uuid.UUID | None = None, child_id: uuid.UUID | None = None
) -> ChildViewPrincipal:
    return ChildViewPrincipal(
        child_id=child_id or uuid.uuid4(),
        device_id=uuid.uuid4(),
        parent_id=parent_id or uuid.uuid4(),
    )
