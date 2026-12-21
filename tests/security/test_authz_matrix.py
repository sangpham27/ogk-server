"""Authorization matrix: every registered route by every principal kind (T055; FR-008, FR-009).

The expected outcome of each cell is derived from the structured ``x-authorization`` object of the
operation in contracts/openapi.yaml (P-3), so the matrix grows by itself as stories register
routes. Each principal kind has a credential factory: sessions sign in; the device is enrolled
for parent A's child, and the child-view token is issued through that device (US2).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from tests._support.accounts import (
    API,
    PASSWORD,
    active_parent,
    bootstrap_admin,
    create_child,
    provision_parent,
    sign_in,
)
from tests.api.conftest import openapi

pytestmark = [pytest.mark.security, pytest.mark.req("FR-008", "FR-009", "FR-142")]

PRINCIPALS = ("none", "parent", "other_parent", "admin", "device", "child_view")
DENIALS = {
    "UNAUTHENTICATED",
    "ROLE_NOT_PERMITTED",
    "CSRF_FAILED",
    "PASSWORD_CHANGE_REQUIRED",
    "FORBIDDEN",
}
# Valid bodies, so that ownership is decided before validation can answer first.
EXAMPLE_BODIES: dict[str, dict[str, Any]] = {
    "login": {"email": "nobody@example.com", "password": "Not-The-Password-1"},
    "changePassword": {"current_password": "Not-The-Password-1", "new_password": "x"},
    "adminCreateParent": {"email": "matrix@example.com", "display_name": "M"},
    "updateMe": {"display_name": "Matrix"},
    "createChild": {"display_name": "Matrix", "age_band": "UNDER_6", "time_zone": "UTC"},
    "updateChild": {"version": 1},
    "createEnrollmentCode": {"consent_acknowledged": True, "consent_text_version": "v1"},
    "renameDevice": {"name": "Matrix", "version": 1},
    "publishChildPolicy": {"expected_version": 1, "content": {}},
    "publishDevicePolicy": {"expected_version": 0, "content": {}},
    "requestActivityDeletion": {},  # US8: all data
    "childViewCreateRequest": {"type": "ADDITIONAL_TIME"},  # US10
    "approveChildRequest": {},  # US10: no note
    "rejectChildRequest": {},  # US10: no note
}
# Valid query strings, so ownership is decided before validation can answer first (US11 report
# GET routes require from/to, and the screen-time reports also period). Contract Pack v1.9.0.
_REPORT_RANGE = {"from": "2026-11-22", "to": "2026-11-28"}
EXAMPLE_QUERIES: dict[str, dict[str, str]] = {
    "reportScreenTime": {**_REPORT_RANGE, "period": "daily"},
    "reportTopApps": _REPORT_RANGE,
    "reportTopDomains": _REPORT_RANGE,
    "reportBlockedCounts": _REPORT_RANGE,
    "childViewReportScreenTime": {**_REPORT_RANGE, "period": "daily"},
    "childViewReportTopApps": _REPORT_RANGE,
    "childViewReportTopDomains": _REPORT_RANGE,
    "childViewReportBlocked": _REPORT_RANGE,
}


def contract_operations() -> dict[tuple[str, str], dict[str, Any]]:
    operations = {}
    for path, item in openapi()["paths"].items():
        for method, operation in item.items():
            if method in {"get", "post", "put", "patch", "delete"}:
                operations[(method.upper(), path)] = operation
    return operations


def registered_routes(app: Any) -> list[tuple[str, str]]:
    routes = []
    for context in iter_route_contexts(app.routes):
        if isinstance(context.original_route, APIRoute) and context.path.startswith(API):
            for method in sorted(set(context.methods or ()) - {"HEAD", "OPTIONS"}):
                routes.append((method, context.path.removeprefix(API)))
    return routes


@dataclass
class World:
    app: Any
    client: TestClient
    child_id: str
    target_parent_id: str
    deletable_child_id: str  # DELETE /children/{child_id} gets its own child (US8)
    emails: dict[str, str]
    bearers: dict[str, str]

    def credentials(self, principal: str) -> tuple[dict[str, str], dict[str, str]]:
        """Headers with and without the CSRF token, for a fresh credential of ``principal``."""
        if principal == "none":
            return {}, {}
        if principal in ("device", "child_view"):
            bearer = {"Authorization": f"Bearer {self.bearers[principal]}"}
            return bearer, bearer
        session = sign_in(self.app, self.emails[principal], PASSWORD)
        return session.headers(), session.headers(csrf=False)


@pytest.fixture
def world(business_app: Any, bclient: TestClient) -> World:
    admin_account = bootstrap_admin(business_app)
    admin = sign_in(business_app, admin_account.email, admin_account.password)
    a = active_parent(business_app, bclient, admin, "a@example.com")
    active_parent(business_app, bclient, admin, "b@example.com")
    session_a = sign_in(business_app, a.email, a.password)
    child_id = create_child(bclient, session_a).json()["id"]
    code = bclient.post(
        f"{API}/children/{child_id}/enrollment-codes",
        json=EXAMPLE_BODIES["createEnrollmentCode"],
        headers=session_a.headers(),
    ).json()["code"]
    enrolled = bclient.post(
        f"{API}/device/enrollments",
        json={
            "pairing_code": code,
            "device_fingerprint": "fp-authorization-matrix-01",
            "device_name": "Matrix PC",
            "agent_version": "1.0.0",
            "os_version": "Windows 11",
        },
    ).json()
    child_view = bclient.post(
        f"{API}/device/child-view-tokens",
        headers={"Authorization": f"Bearer {enrolled['access_token']}"},
    ).json()["token"]
    target, _ = provision_parent(bclient, admin, "target@example.com")
    deletable = create_child(bclient, session_a, display_name="Deletable").json()["id"]
    return World(
        app=business_app,
        client=bclient,
        child_id=child_id,
        target_parent_id=str(target),
        deletable_child_id=deletable,
        emails={"parent": a.email, "other_parent": "b@example.com", "admin": admin_account.email},
        bearers={"device": enrolled["access_token"], "child_view": child_view},
    )


def expected(principal: str, auth: dict[str, Any], *, names_resource: bool = False) -> str:
    if auth["access"] == "public":
        return "allowed"
    if principal == "none":
        return "unauthenticated"
    kind = "session" if principal in ("parent", "other_parent", "admin") else principal
    if kind not in auth["principals"]:
        return "unauthenticated"
    if kind == "session":
        role = "ADMIN" if principal == "admin" else "PARENT"
        if role not in auth["roles"]:
            return "role"
        if principal == "other_parent" and auth["ownership"] == "household" and names_resource:
            return "hidden"  # another household's resource looks absent (NFR-004)
    return "allowed"


def concrete(path: str, world: World, method: str = "GET") -> tuple[str, bool]:
    """Fill path parameters; the flag tells whether a household resource of parent A is named.
    Deleting a child uses a child of its own, so the cells after it still find ``child_id``."""
    owned = "{child_id}" in path
    deletes_child = (method, path) == ("DELETE", "/children/{child_id}")
    path = path.replace("{child_id}", world.deletable_child_id if deletes_child else world.child_id)
    path = path.replace("{parent_id}", world.target_parent_id)
    path = path.replace("{version}", "1")  # policy versions start at 1
    while "{" in path:
        start, end = path.index("{"), path.index("}")
        path = path[:start] + str(uuid.uuid4()) + path[end + 1 :]
    return path, owned


def code_of(response: Any) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("error", {}).get("code") if isinstance(body, dict) else None


Check = Callable[[Any], str | None]


EXPECTED_DENIAL = {
    "unauthenticated": (401, "UNAUTHENTICATED"),
    "role": (403, "ROLE_NOT_PERMITTED"),
    "hidden": (404, "NOT_FOUND"),
}


def check(outcome: str, owned: bool) -> Check:
    def verify(r: Any) -> str | None:
        code = code_of(r)
        if r.status_code >= 500:
            return f"server error {r.status_code}"
        if outcome in EXPECTED_DENIAL:
            status, expected_code = EXPECTED_DENIAL[outcome]
            if (r.status_code, code) != (status, expected_code):
                hint = " (add an example body?)" if outcome == "hidden" else ""
                return f"expected {status} {expected_code}, got {r.status_code} {code}{hint}"
            return None
        if code in DENIALS:
            return f"expected access, got {r.status_code} {code}"
        if owned and r.status_code == 404:
            return "own household resource reported as not found"
        return None

    return verify


def test_every_registered_route_is_a_contract_operation(business_app: Any) -> None:
    operations = contract_operations()
    stray = [route for route in registered_routes(business_app) if route not in operations]
    assert stray == []
    for route in registered_routes(business_app):
        auth = operations[route]["x-authorization"]
        assert auth["access"] in ("public", "authenticated"), route
        assert set(auth["principals"]) <= {"session", "device", "child_view"}, route


def test_the_matrix_covers_this_stories_routes(business_app: Any) -> None:
    routes = set(registered_routes(business_app))
    expected_routes = {
        ("POST", "/auth/login"),
        ("GET", "/admin/parents"),
        ("PATCH", "/children/{child_id}"),
    }
    assert expected_routes <= routes


@pytest.mark.req("FR-085", "FR-051")  # FR-051: deviceUploadEvents, US5 (T351)
def test_every_cell_of_the_authorization_matrix(world: World) -> None:
    """Every principal against every implemented operation, including FR-085: the ``admin``
    principal is refused (403 ``ROLE_NOT_PERMITTED``) on every household route, so an
    administrator can read no child, activity, report or policy and issue no command."""
    operations = contract_operations()
    failures = []
    cells = 0
    for method, template in registered_routes(world.app):
        operation = operations[(method, template)]
        auth = operation["x-authorization"]
        body = EXAMPLE_BODIES.get(operation["operationId"])
        params = EXAMPLE_QUERIES.get(operation["operationId"])
        for principal in PRINCIPALS:
            path, owned = concrete(template, world, method)
            outcome = expected(principal, auth, names_resource=owned)
            headers, _ = world.credentials(principal)
            r = world.client.request(
                method, f"{API}{path}", params=params, json=body, headers=headers
            )
            problem = check(outcome, owned and principal == "parent")(r)
            cells += 1
            if problem:
                failures.append(f"{method} {template} as {principal}: {problem}")
    assert failures == []
    assert cells >= 6 * 10


def test_every_csrf_protected_operation_refuses_a_missing_token(world: World) -> None:
    operations = contract_operations()
    failures = []
    for method, template in registered_routes(world.app):
        operation = operations[(method, template)]
        auth = operation["x-authorization"]
        if not auth["csrf"]:
            # Without CSRF: reads, public routes, and bearer-only routes (no cookie to forge).
            bearer_only = "session" not in auth["principals"]
            assert method == "GET" or auth["access"] == "public" or bearer_only, (method, template)
            continue
        for principal in ("parent", "admin"):
            if expected(principal, auth) != "allowed":
                continue
            path, _ = concrete(template, world, method)
            _, without_csrf = world.credentials(principal)
            body = EXAMPLE_BODIES.get(operation["operationId"])
            params = EXAMPLE_QUERIES.get(operation["operationId"])
            r = world.client.request(
                method, f"{API}{path}", params=params, json=body, headers=without_csrf
            )
            if (r.status_code, code_of(r)) != (403, "CSRF_FAILED"):
                failures.append(f"{method} {template} as {principal}: {r.status_code} {code_of(r)}")
    assert failures == []


def test_the_operations_marked_public_are_the_documented_ones(business_app: Any) -> None:
    operations = contract_operations()
    public = sorted(
        route
        for route in registered_routes(business_app)
        if operations[route]["x-authorization"]["access"] == "public"
    )
    # Adding a public route is deliberate. /device/enrollments: the agent has no credential yet;
    # it presents a pairing code and is rate limited per address (US2.8). /device/tokens/refresh:
    # the refresh token is the credential, bound to the device and its fingerprint (R-10).
    assert public == [
        ("GET", "/health/live"),
        ("GET", "/health/ready"),
        ("POST", "/auth/login"),
        ("POST", "/device/enrollments"),
        ("POST", "/device/tokens/refresh"),
    ]
