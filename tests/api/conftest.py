"""Contract-test harness (tasks T051): validate responses against contracts/openapi.yaml."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry
from referencing.jsonschema import DRAFT202012

OPENAPI = (
    Path(__file__).resolve().parents[2]
    / "specs/001-backend-management-system/contracts/openapi.yaml"
)


@cache
def openapi() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(OPENAPI.read_text(encoding="utf-8"))
    return data


@cache
def _registry() -> Registry:
    return Registry().with_resource("urn:ogk:openapi", DRAFT202012.create_resource(openapi()))


def schema_errors(payload: Any, schema_name: str) -> list[str]:
    if schema_name not in openapi()["components"]["schemas"]:
        raise KeyError(f"schema {schema_name!r} is not in openapi.yaml")
    validator = Draft202012Validator(
        {"$ref": f"urn:ogk:openapi#/components/schemas/{schema_name}"},
        registry=_registry(),
        format_checker=FormatChecker(),
    )
    return sorted(e.message for e in validator.iter_errors(payload))


class Contract:
    """Helpers available to API tests through the ``contract`` fixture."""

    @staticmethod
    def assert_matches(
        response: httpx.Response, schema_name: str, status: int | None = None
    ) -> Any:
        if status is not None:
            assert response.status_code == status, response.text
        body = response.json()
        errors = schema_errors(body, schema_name)
        assert not errors, f"{schema_name}: {errors}"
        return body

    @staticmethod
    def assert_error(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
        assert response.status_code == status, response.text
        body = Contract.assert_matches(response, "ErrorResponse")
        assert body["error"]["code"] == code
        assert body["error"]["request_id"] == response.headers["X-Request-ID"]
        error: dict[str, Any] = body["error"]
        return error


@pytest.fixture
def contract() -> type[Contract]:
    return Contract
