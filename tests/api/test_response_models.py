"""Every route declares its contract response model (task T300; Constitution IV).

- Structure: each JSON route under ``/api/v1`` has a ``response_model`` named like its
  contracts/openapi.yaml schema, with the same fields: every contract-required field, nothing
  the contract does not list, and nested objects checked the same way. A contract field that no
  current story produces yet is listed in ``NOT_YET_PRODUCED`` with the story that adds it.
- Leaks: a body builder that returns one field too many (a hash, a token, an internal id) must
  not reach the client, because the response model filters the answer to the contract's fields.
"""

from __future__ import annotations

import types
import typing
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from pydantic import BaseModel

from ogk.modules.devices.presentation import routers as device_routes
from ogk.modules.households.presentation import routers as children_routes
from ogk.modules.identity.presentation import routers as identity_routes
from tests._support.accounts import API, Session
from tests.api.conftest import openapi
from tests.api.devices.conftest import (
    Household,
    enroll_new,
    new_household,
    refresh,
)
from tests.api.devices.conftest import admin as admin  # noqa: PLC0414 - re-exported fixture

pytestmark = [pytest.mark.api, pytest.mark.req("FR-013", "FR-017", "FR-022")]

# Contract fields that no implemented story produces yet; the model adds them with the story.
NOT_YET_PRODUCED = {
    ("Child", "device_count"): "no story assigned yet (open note under T300 in tasks.md)",
}


# ----------------------------------------------------------------------------- contract schemas
def _component(ref: str) -> tuple[str, dict[str, Any]]:
    name = ref.rsplit("/", 1)[-1]
    return name, openapi()["components"]["schemas"][name]


def _flatten(schema: dict[str, Any]) -> dict[str, Any]:
    """Merge ``allOf`` parts and resolve a top-level ``$ref`` into one object schema."""
    if "$ref" in schema:
        return _flatten(_component(schema["$ref"])[1])
    if "allOf" in schema:
        merged: dict[str, Any] = {"properties": {}, "required": []}
        for part in schema["allOf"]:
            flat = _flatten(part)
            merged["properties"].update(flat.get("properties", {}))
            merged["required"] += flat.get("required", [])
        return merged
    return schema


def _object_model(annotation: Any) -> type[BaseModel] | None:
    """The model inside ``Model``, ``Model | None`` or ``list[Model]``, if any."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    if isinstance(annotation, types.UnionType) or typing.get_origin(annotation) in (
        typing.Union,
        list,
    ):
        for arg in typing.get_args(annotation):
            found = _object_model(arg)
            if found is not None:
                return found
    return None


def _compare(model: type[BaseModel], schema: dict[str, Any], where: str) -> list[str]:
    flat = _flatten(schema)
    contract = set(flat.get("properties", {}))
    required = set(flat.get("required", []))
    # A field is matched by its serialization name: its alias when it has one (a contract field
    # such as ``from`` is a reserved word, so the model names it ``from_`` with alias ``from``).
    by_name = {(info.alias or name): info for name, info in model.model_fields.items()}
    fields = set(by_name)
    problems = [f"{where}: {f} is not in the contract" for f in sorted(fields - contract)]
    problems += [f"{where}: required {f} is missing" for f in sorted(required - fields)]
    problems += [
        f"{where}: contract field {f} is missing"
        for f in sorted(contract - fields - required)
        if (where, f) not in NOT_YET_PRODUCED
    ]
    for name in sorted(fields & contract):
        prop = flat["properties"][name]
        if prop.get("type") == "array":
            prop = prop.get("items", {})
        nested = _object_model(by_name[name].annotation)
        if "$ref" in prop:
            ref_name, _ = _component(prop["$ref"])
            if ref_name in {
                "Uuid",
                "Timestamp",
                "AgeBand",
                "LocalDate",
                "DisplayName",
                "Hostname",
                "CommandType",
                "CommandStatus",  # US6 (approved 2026-12-13)
                "RequestStatus",  # US10: a string enum, like CommandStatus (listed at STOP 2)
                "ReportDayStatus",  # US11: a string enum (DATA / EMPTY / UNAVAILABLE)
                "UnavailableReason",  # US11: a string enum (DELETED / RETENTION)
                "CategoryCode",
                "RegistrableDomain",
            }:
                continue
            if nested is None or nested.__name__ != ref_name:
                problems.append(f"{where}.{name}: expected model {ref_name}")
                continue
            problems += _compare(nested, prop, ref_name)
        elif prop.get("type") == "object" and "properties" in prop:
            if nested is None:
                problems.append(f"{where}.{name}: expected a nested model")
                continue
            problems += _compare(nested, prop, f"{where}.{name}")
    return problems


def _success(operation: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
    code, response = next((c, r) for c, r in operation["responses"].items() if str(c)[0] == "2")
    schema = response.get("content", {}).get("application/json", {}).get("schema")
    return int(code), schema


def _api_routes(app: Any) -> list[Any]:
    """Effective routes, with included routers resolved (FastAPI includes them lazily)."""
    routes = [
        c
        for c in iter_route_contexts(app.routes)
        if isinstance(c.original_route, APIRoute) and c.path.startswith(API)
    ]
    assert routes, "no API routes found"
    return routes


def test_every_json_route_declares_the_contract_response_model(business_app: Any) -> None:
    problems: list[str] = []
    for route in _api_routes(business_app):
        path = route.path.removeprefix(API)
        status_code = route.original_route.status_code
        for method in sorted(set(route.methods or ()) - {"HEAD", "OPTIONS"}):
            operation = openapi()["paths"][path][method.lower()]
            status, schema = _success(operation)
            where = f"{method} {path}"
            if schema is None:  # 204: no body, so no model
                if route.response_model is not None or status_code != status:
                    problems.append(f"{where}: expected {status} without a response model")
                continue
            model = _object_model(route.response_model)
            if model is None:
                problems.append(f"{where}: no response model")
                continue
            is_list = typing.get_origin(route.response_model) is list
            if is_list != (schema.get("type") == "array"):
                problems.append(f"{where}: list/array shape differs from the contract")
            target = schema.get("items", schema)
            name = _component(target["$ref"])[0]
            if model.__name__ != name:
                problems.append(f"{where}: model {model.__name__}, contract {name}")
            problems += _compare(model, target, name)
    assert not problems, "\n".join(problems)


# ----------------------------------------------------------------------------- leaks
LEAK = "leaked_internal_field"


def _leaky(original: Callable[..., Any]) -> Callable[..., Any]:
    def build(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {**jsonable_encoder(original(*args, **kwargs)), LEAK: "must-not-reach-the-client"}

    return build


@pytest.fixture
def home(business_app: Any, bclient: TestClient, admin: Session) -> Household:
    return new_household(business_app, bclient, admin, "leak-parent@example.test")


Request = Callable[[TestClient, Household, Session], Any]


def _child(c: TestClient, h: Household, _a: Session) -> Any:
    return c.get(f"{API}/children/{h.child_id}", headers=h.session.headers())


def _children(c: TestClient, h: Household, _a: Session) -> Any:
    return c.get(f"{API}/children", headers=h.session.headers())


def _me(c: TestClient, h: Household, _a: Session) -> Any:
    return c.get(f"{API}/parents/me", headers=h.session.headers())


def _session(c: TestClient, h: Household, _a: Session) -> Any:
    return c.get(f"{API}/auth/session", headers=h.session.headers())


def _parents(c: TestClient, _h: Household, a: Session) -> Any:
    return c.get(f"{API}/admin/parents", headers=a.headers())


def _device(c: TestClient, h: Household, _a: Session) -> Any:
    device = enroll_new(c, h)
    return c.get(f"{API}/devices/{device.device_id}", headers=h.session.headers())


def _devices(c: TestClient, h: Household, _a: Session) -> Any:
    enroll_new(c, h)
    return c.get(f"{API}/children/{h.child_id}/devices", headers=h.session.headers())


def _refresh(c: TestClient, h: Household, _a: Session) -> Any:
    return refresh(c, enroll_new(c, h))


@pytest.mark.parametrize(
    ("module", "builder", "request_"),
    [
        (children_routes, "child_view", _child),
        (children_routes, "child_view", _children),
        (identity_routes, "_profile", _me),
        (identity_routes, "_session_info", _session),
        (identity_routes, "_account", _parents),
        (device_routes, "device_body", _device),
        (device_routes, "device_body", _devices),
        (device_routes, "token_pair", _refresh),
    ],
    ids=[
        "child",
        "child-page",
        "parent-profile",
        "session-info",
        "parent-account-page",
        "device",
        "device-list",
        "token-pair",
    ],
)
def test_a_field_outside_the_contract_never_reaches_the_client(
    monkeypatch: pytest.MonkeyPatch,
    bclient: TestClient,
    *,
    home: Household,
    admin: Session,
    module: Any,
    builder: str,
    request_: Request,
) -> None:
    monkeypatch.setattr(module, builder, _leaky(getattr(module, builder)))
    response = request_(bclient, home, admin)
    assert response.status_code == 200, response.text
    assert LEAK not in response.text


def test_a_body_missing_a_contract_field_is_a_500_that_echoes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    business_app: Any,
    bclient: TestClient,
    home: Household,
    contract: Any,
) -> None:
    original = children_routes.child_view

    def incomplete(child: Any) -> dict[str, Any]:
        body: dict[str, Any] = jsonable_encoder(original(child))
        del body["version"]
        return body

    monkeypatch.setattr(children_routes, "child_view", incomplete)
    with TestClient(
        business_app, base_url="https://testserver", raise_server_exceptions=False
    ) as quiet:
        response = quiet.get(f"{API}/children/{home.child_id}", headers=home.session.headers())
    # The catch-all 500 is answered outside the request-id middleware, so only the body is
    # checked here (as in tests/unit/platform/test_web_primitives.py).
    body = contract.assert_matches(response, "ErrorResponse", 500)
    assert body["error"]["code"] == "INTERNAL"
    assert home.child_id not in response.text
