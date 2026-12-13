"""Web primitives (T023; research R-27, R-31, R-14/C1; NFR-004, NFR-013, NFR-016)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import pytest
from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field

from ogk.platform.web.errors import install_error_handlers
from ogk.platform.web.idempotency import (
    REPLAY_HEADER,
    IdempotencyKeyReused,
    check_replay,
    request_hash,
)
from ogk.platform.web.middleware import install_middleware
from ogk.platform.web.pagination import CursorCodec, InvalidCursor
from ogk.platform.web.request_context import RequestContext, get_request_context, resolve_client_ip
from ogk.shared.domain.errors import Conflict, NotFound

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-004", "NFR-013", "NFR-016")]


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=5)
    count: int


STORE: dict[str, tuple[bytes, dict[str, Any]]] = {}


def make_app(trusted: list[str] | None = None) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    install_middleware(app, trusted_proxies=trusted or [], max_body_bytes=1024 * 1024)

    @app.post("/items")
    def create(item: Item) -> dict[str, Any]:
        return item.model_dump()

    @app.get("/missing")
    def missing() -> None:
        raise NotFound()

    @app.get("/conflict")
    def conflict() -> None:
        raise Conflict("VERSION_CONFLICT", context={"current_version": 5})

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("SELECT * FROM users WHERE password='x'")

    @app.get("/ctx")
    def ctx(c: Annotated[RequestContext, Depends(get_request_context)]) -> dict[str, Any]:
        return {"request_id": c.request_id, "ip": c.client_ip}

    @app.post("/idem")
    def idem(
        request: Request, body: dict[str, Any], key: Annotated[str, Header(alias="Idempotency-Key")]
    ) -> Any:
        digest = request_hash(body)
        if key in STORE:
            stored_hash, resource = STORE[key]
            check_replay(stored_hash, digest)
            return JSONResponse(resource, status_code=200, headers={REPLAY_HEADER: "true"})
        STORE[key] = (digest, {"id": str(uuid.uuid4()), **body})
        return STORE[key][1]

    return app


def client(app: FastAPI) -> TestClient:
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


def test_error_response_has_code_message_request_id() -> None:
    r = client(make_app()).get("/missing")
    assert r.status_code == 404
    body = r.json()["error"]
    assert body["code"] == "NOT_FOUND"
    assert body["message"]
    assert body["request_id"] == r.headers["X-Request-ID"]


def test_conflict_carries_safe_context() -> None:
    r = client(make_app()).get("/conflict")
    assert r.status_code == 409
    assert r.json()["error"]["details"][0]["context"] == {"current_version": 5}


def test_validation_errors_carry_field_paths_but_never_values() -> None:
    r = client(make_app()).post(
        "/items", json={"name": "TOO-LONG-SECRET", "count": "x", "extra": "window title"}
    )
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_FAILED"
    fields = {d["field"] for d in err["details"]}
    assert {"name", "count", "extra"} <= fields
    assert "TOO-LONG-SECRET" not in r.text
    assert "window title" not in r.text


def test_internal_errors_expose_nothing() -> None:
    r = client(make_app()).get("/boom")
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "INTERNAL"
    assert "SELECT" not in r.text
    assert "password" not in r.text


def test_unknown_route_uses_error_contract() -> None:
    r = client(make_app()).get("/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.req("FR-114")  # reused by US5 (T351)
def test_body_over_1_mib_is_rejected_with_413() -> None:
    r = client(make_app()).post(
        "/items", content=b"x" * (1024 * 1024 + 1), headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_cursor_roundtrip_and_tamper_detection() -> None:
    codec = CursorCodec(b"c" * 32)
    cursor = codec.encode({"ts": "2026-11-29T00:00:00Z", "id": "abc"})
    assert codec.decode(cursor) == {"ts": "2026-11-29T00:00:00Z", "id": "abc"}
    tampered = cursor[:-2] + ("AA" if cursor[-2:] != "AA" else "BB")
    with pytest.raises(InvalidCursor):
        codec.decode(tampered)
    with pytest.raises(InvalidCursor):
        CursorCodec(b"d" * 32).decode(cursor)


@pytest.mark.parametrize(
    ("peer", "xff", "trusted", "expected"),
    [
        ("203.0.113.9", None, [], "203.0.113.9"),
        ("203.0.113.9", "198.51.100.1", [], "203.0.113.9"),  # untrusted peer: XFF ignored
        ("10.0.0.1", "198.51.100.1", ["10.0.0.1"], "198.51.100.1"),
        ("10.0.0.1", "6.6.6.6, 198.51.100.1, 10.0.0.2", ["10.0.0.1", "10.0.0.2"], "198.51.100.1"),
        ("10.0.0.1", "garbage", ["10.0.0.1"], "10.0.0.1"),
        (None, None, [], None),  # never invented
    ],
)
def test_trusted_client_ip_resolution(
    peer: str | None, xff: str | None, trusted: list[str], expected: str | None
) -> None:
    assert resolve_client_ip(peer, xff, trusted) == expected


def test_request_context_exposes_request_id_and_ip() -> None:
    r = client(make_app()).get("/ctx", headers={"X-Request-ID": "not valid!"})
    body = r.json()
    assert body["request_id"] == r.headers["X-Request-ID"]
    assert body["request_id"] != "not valid!"  # unsafe incoming ids are replaced
    assert body["ip"] is not None


@pytest.mark.req("FR-056")  # reused by US6 (T369)
def test_idempotency_replay_and_body_mismatch() -> None:
    STORE.clear()
    c = client(make_app())
    key = str(uuid.uuid4())
    first = c.post("/idem", json={"a": 1}, headers={"Idempotency-Key": key})
    assert first.status_code == 200
    replay = c.post("/idem", json={"a": 1}, headers={"Idempotency-Key": key})
    assert replay.status_code == 200
    assert replay.headers[REPLAY_HEADER] == "true"
    assert replay.json() == first.json()
    mismatch = c.post("/idem", json={"a": 2}, headers={"Idempotency-Key": key})
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


@pytest.mark.req("FR-056")  # reused by US6 (T369)
def test_request_hash_is_order_independent() -> None:
    assert request_hash({"a": 1, "b": [1, 2]}) == request_hash({"b": [1, 2], "a": 1})
    with pytest.raises(IdempotencyKeyReused):
        check_replay(request_hash({"a": 1}), request_hash({"a": 2}))
