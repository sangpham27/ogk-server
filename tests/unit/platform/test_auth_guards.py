"""Route-family guards, role guard, CSRF (T025; research R-08, R-11, R-28; FR-007, FR-008)."""

from __future__ import annotations

import uuid
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from ogk.platform.security.tokens import TokenGenerator
from ogk.platform.web.auth_guards import (
    ChildViewPrincipal,
    DevicePrincipal,
    PrincipalKind,
    PrincipalResolvers,
    SessionPrincipal,
    require_child_view,
    require_device,
    require_session,
)
from ogk.platform.web.csrf import CSRF_HEADER, csrf_matches
from ogk.platform.web.errors import install_error_handlers

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-007", "FR-008")]

PARENT = uuid.uuid4()
CSRF = "csrf-token-value"


class FakeSessionResolver:
    kind = PrincipalKind.SESSION

    def __init__(self, role: str = "PARENT", must_change: bool = False) -> None:
        self.role = role
        self.must_change = must_change

    def resolve(self, credential: str) -> SessionPrincipal | None:
        if credential != "good-session":
            return None
        return SessionPrincipal(
            user_id=PARENT,
            session_id=uuid.uuid4(),
            role=self.role,
            csrf_token_hash=TokenGenerator.hash_token(CSRF),
            must_change_password=self.must_change,
        )


class FakeBearerResolver:
    def __init__(self, kind: PrincipalKind, token: str) -> None:
        self.kind = kind
        self.token = token

    def resolve(self, credential: str) -> DevicePrincipal | ChildViewPrincipal | None:
        if credential != self.token:
            return None
        if self.kind is PrincipalKind.DEVICE:
            return DevicePrincipal(device_id=uuid.uuid4(), child_id=uuid.uuid4(), parent_id=PARENT)
        return ChildViewPrincipal(child_id=uuid.uuid4(), device_id=uuid.uuid4(), parent_id=PARENT)


def make_app(session: FakeSessionResolver | None = None) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.state.principal_resolvers = PrincipalResolvers(
        session=session or FakeSessionResolver(),
        device=FakeBearerResolver(PrincipalKind.DEVICE, "device-token"),
        child_view=FakeBearerResolver(PrincipalKind.CHILD_VIEW, "child-token"),
    )

    @app.get("/parent")
    def parent_get(
        p: Annotated[SessionPrincipal, Depends(require_session("PARENT"))],
    ) -> dict[str, str]:
        return {"user": str(p.user_id)}

    @app.post("/parent")
    def parent_post(
        p: Annotated[SessionPrincipal, Depends(require_session("PARENT"))],
    ) -> dict[str, str]:
        return {"ok": "yes"}

    @app.post("/auth/password")
    def change_pw(
        p: Annotated[
            SessionPrincipal,
            Depends(require_session("PARENT", "ADMIN", allow_password_change=True)),
        ],
    ) -> dict[str, str]:
        return {"ok": "yes"}

    @app.get("/device")
    def device(p: Annotated[DevicePrincipal, Depends(require_device)]) -> dict[str, str]:
        return {"device": str(p.device_id)}

    @app.get("/child-view")
    def child(p: Annotated[ChildViewPrincipal, Depends(require_child_view)]) -> dict[str, str]:
        return {"child": str(p.child_id)}

    return app


def client(app: FastAPI) -> TestClient:
    return TestClient(app, base_url="https://testserver")


def _code(response: object) -> str:
    return response.json()["error"]["code"]  # type: ignore[attr-defined, no-any-return]


def test_deny_by_default_without_credentials() -> None:
    c = client(make_app())
    for path in ("/parent", "/device", "/child-view"):
        r = c.get(path)
        assert r.status_code == 401
        assert _code(r) == "UNAUTHENTICATED"


def test_each_route_family_accepts_exactly_one_principal_kind() -> None:
    c = client(make_app())
    c.cookies.set("ogk_session", "good-session")
    assert c.get("/parent").status_code == 200
    # Session cookie is ignored on bearer families; bearer tokens are ignored on session routes.
    assert c.get("/device").status_code == 401
    c.cookies.clear()
    assert c.get("/device", headers={"Authorization": "Bearer device-token"}).status_code == 200
    assert c.get("/child-view", headers={"Authorization": "Bearer device-token"}).status_code == 401
    assert c.get("/device", headers={"Authorization": "Bearer child-token"}).status_code == 401
    assert c.get("/child-view", headers={"Authorization": "Bearer child-token"}).status_code == 200
    assert c.get("/parent", headers={"Authorization": "Bearer device-token"}).status_code == 401


def test_query_string_tokens_are_never_accepted() -> None:
    c = client(make_app())
    assert c.get("/device?access_token=device-token").status_code == 401


def test_role_guard_rejects_other_roles() -> None:
    c = client(make_app(FakeSessionResolver(role="ADMIN")))
    c.cookies.set("ogk_session", "good-session")
    r = c.get("/parent")
    assert r.status_code == 403
    assert _code(r) == "ROLE_NOT_PERMITTED"


def test_unsafe_methods_require_matching_csrf_token() -> None:
    c = client(make_app())
    c.cookies.set("ogk_session", "good-session")
    r = c.post("/parent")
    assert r.status_code == 403
    assert _code(r) == "CSRF_FAILED"
    assert c.post("/parent", headers={CSRF_HEADER: "wrong"}).status_code == 403
    assert c.post("/parent", headers={CSRF_HEADER: CSRF}).status_code == 200


def test_password_change_gate() -> None:
    c = client(make_app(FakeSessionResolver(must_change=True)))
    c.cookies.set("ogk_session", "good-session")
    r = c.get("/parent")
    assert r.status_code == 403
    assert _code(r) == "PASSWORD_CHANGE_REQUIRED"
    assert c.post("/auth/password", headers={CSRF_HEADER: CSRF}).status_code == 200


def test_csrf_comparison_uses_hashes_and_constant_time() -> None:
    expected = TokenGenerator.hash_token("abc")
    assert csrf_matches("abc", expected)
    assert not csrf_matches("abd", expected)
    assert not csrf_matches(None, expected)
    assert not csrf_matches("", expected)
