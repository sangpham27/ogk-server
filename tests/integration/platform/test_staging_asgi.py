"""Staging through ``ogk.asgi:app`` behind a managed TLS edge (research R-02, R-13)."""

from __future__ import annotations

import importlib
import io
import json
import logging
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Any

import pytest
from fastapi import APIRouter, Depends, FastAPI, WebSocket
from fastapi.testclient import TestClient
from sqlalchemy.exc import DatabaseError
from starlette.websockets import WebSocketDisconnect

from ogk import main as main_module
from ogk.main import create_app
from ogk.platform.config import load_settings
from ogk.platform.db import migrate as migrate_module
from ogk.platform.instance import RESTORE_MARKER, StartupRefused, acquire_instance_lock
from ogk.platform.logging import JsonFormatter, RedactionFilter
from ogk.platform.security.keys_cli import generate_dev_keys
from ogk.platform.transport import ManagedEdgeMiddleware
from ogk.platform.web.auth_guards import (
    SessionPrincipal,
    require_device,
    require_session,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("NFR-001", "NFR-005", "FR-008", "FR-007")]

HOST = "ogk-staging.example.test"
URL = f"https://{HOST}"
EXTERNAL = ("203.0.113.7", 40000)
PUBLIC_ROUTES = {"/api/v1/health/live", "/api/v1/health/ready"}


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    for name in [n for n in os.environ if n.startswith("OGK_")]:
        monkeypatch.delenv(name)
    for name in ("WEB_CONCURRENCY", "FORWARDED_ALLOW_IPS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "data"
    values = {
        "OGK_ENV": "staging",
        "OGK_DEPLOYMENT_MODE": "cloud",
        "OGK_TLS_MODE": "managed",
        "OGK_ALLOWED_HOSTS": HOST,
        "OGK_DATA_DIR": str(data),
        "OGK_EXPOSE_DOCS": "true",
        **generate_dev_keys(key_prefix="stg-"),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    sys.modules.pop("ogk.asgi", None)
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield data
    sys.modules.pop("ogk.asgi", None)
    root.handlers, root.level = handlers, level
    logging.getLogger("uvicorn.access").disabled = False


def load_app() -> FastAPI:
    app: FastAPI = importlib.import_module("ogk.asgi").app
    return app


def external(app: FastAPI, base_url: str = URL) -> TestClient:
    return TestClient(app, base_url=base_url, client=EXTERNAL)


def _startup(app: FastAPI) -> None:
    with external(app):
        pass


def test_fresh_staging_database_is_migrated_then_ready(env: Path) -> None:
    assert not (env / "ogk.sqlite3").exists()
    with external(load_app()) as c:
        assert c.get("/api/v1/health/ready").json() == {"status": "ok"}
    with external(load_app()) as c:  # a restart against the same file is a no-op migration
        assert c.get("/api/v1/health/ready").status_code == 200


def test_migration_failure_refuses_startup_loudly(env: Path) -> None:
    env.mkdir(parents=True)
    (env / "ogk.sqlite3").write_bytes(b"this is not a database" * 100)
    with pytest.raises(DatabaseError, match="not a database"):
        _startup(load_app())
    with acquire_instance_lock(env):
        pass  # the lock is released after a failed start


def test_missing_migration_scripts_refuse_startup(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(migrate_module, "candidate_directories", lambda: [env / "nowhere"])
    with pytest.raises(StartupRefused, match="migration"):
        _startup(load_app())


def test_migrations_are_found_from_the_app_directory_as_a_fallback(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-editable install has no migrations beside the package: use the app directory."""
    app_root = env.parent / "app-root"
    (app_root / "migrations").mkdir(parents=True)
    (app_root / "migrations" / "env.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(migrate_module, "PACKAGE_MIGRATIONS", env / "not-installed")
    monkeypatch.chdir(app_root)
    assert migrate_module.find_migrations_dir() == app_root / "migrations"


def test_restore_marker_blocks_staging_before_migrating(env: Path) -> None:
    env.mkdir(parents=True)
    (env / RESTORE_MARKER).write_text("pending", encoding="utf-8")
    with pytest.raises(StartupRefused, match="restore"):
        _startup(load_app())
    assert not (env / "ogk.sqlite3").exists() or (env / "ogk.sqlite3").stat().st_size == 0


def test_second_instance_on_the_same_disk_is_refused(env: Path) -> None:
    with acquire_instance_lock(env), pytest.raises(StartupRefused, match="lock"):
        _startup(load_app())


def test_external_requests_are_served_with_hsts(env: Path) -> None:
    with external(load_app()) as c:
        r = c.get("/api/v1/health/live")
        assert r.status_code == 200
        assert r.headers["Strict-Transport-Security"].startswith("max-age=")
        assert c.get("/api/v1/docs").status_code == 200
        proxied = {"X-Forwarded-For": "198.51.100.9", "X-Forwarded-Proto": "https"}
        assert c.get("/api/v1/health/live", headers=proxied).status_code == 200


def test_docs_follow_the_expose_setting_in_staging(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OGK_EXPOSE_DOCS", "false")
    with external(load_app()) as c:
        assert c.get("/api/v1/docs").status_code == 404
        assert c.get("/api/v1/openapi.json").status_code == 404


@pytest.mark.parametrize("proto", ["http", "HTTP", "http, https"])
def test_request_reported_as_plaintext_by_the_edge_is_refused(env: Path, proto: str) -> None:
    with external(load_app()) as c:
        r = c.get("/api/v1/health/live", headers={"X-Forwarded-Proto": proto})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "TRANSPORT_NOT_ALLOWED"


def test_forwarded_headers_never_widen_access(env: Path) -> None:
    spoofed = {"X-Forwarded-Host": HOST, "Forwarded": f"host={HOST};proto=https"}
    with external(load_app(), base_url="https://attacker.example") as c:
        r = c.get("/api/v1/openapi.json", headers=spoofed)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "HOST_NOT_ALLOWED"


def test_health_checks_are_exempt_from_the_host_allowlist(env: Path) -> None:
    with external(load_app(), base_url="http://10.0.0.12:8000") as c:
        assert c.get("/api/v1/health/live").status_code == 200
        assert c.get("/api/v1/health/ready").status_code == 200
        assert c.get("/api/v1/docs").status_code == 400


def test_websocket_with_unknown_host_is_closed(env: Path) -> None:
    with (
        external(load_app(), base_url="https://attacker.example") as c,
        pytest.raises(WebSocketDisconnect) as refused,
        c.websocket_connect("/api/v1/x"),
    ):
        pass
    assert refused.value.code == 1008


def test_only_health_endpoints_exist_before_business_features(env: Path) -> None:
    """Tripwire: a new route must be reviewed for authentication before staging exposes it."""
    app = load_app()
    assert set(app.openapi()["paths"]) == PUBLIC_ROUTES


def test_authentication_csrf_and_cors_still_apply_to_external_requests(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OGK_CORS_ORIGINS", "https://dashboard.example.test")
    app = create_app(load_settings(), require_current_schema=False)
    app.add_middleware(ManagedEdgeMiddleware, allowed_hosts=[HOST])

    def add_probes() -> None:
        @app.post("/api/v1/probe-session")
        def probe_session(
            principal: Annotated[SessionPrincipal, Depends(require_session("PARENT"))],
        ) -> dict[str, str]:
            return {"ok": "yes"}

        @app.get("/api/v1/probe-device")
        def probe_device(principal: Annotated[Any, Depends(require_device)]) -> dict[str, str]:
            return {"ok": "yes"}

    # Staging refuses to start with these routes (T257), so they are added once it runs.
    with external(app) as c:
        add_probes()
        assert c.post("/api/v1/probe-session").status_code == 401
        assert c.get("/api/v1/probe-device").status_code == 401
        forged = {"Authorization": "Bearer anything", "X-Forwarded-User": "admin"}
        assert c.get("/api/v1/probe-device", headers=forged).status_code == 401
        preflight = {"Access-Control-Request-Method": "POST"}
        allowed = c.options(
            "/api/v1/probe-session",
            headers={**preflight, "Origin": "https://dashboard.example.test"},
        )
        assert allowed.headers["access-control-allow-origin"] == "https://dashboard.example.test"
        other = c.options(
            "/api/v1/probe-session", headers={**preflight, "Origin": "https://evil.example"}
        )
        assert "access-control-allow-origin" not in other.headers


def test_transport_observation_logs_header_names_but_never_values(env: Path) -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactionFilter())
    logger = logging.getLogger("ogk.transport")
    logger.addHandler(handler)
    try:
        with external(load_app()) as c:
            logger.setLevel(logging.INFO)
            headers = {
                "X-Forwarded-For": "198.51.100.9",
                "Authorization": "Bearer super-secret-token",
                "Cookie": "ogk_session=super-secret-cookie",
            }
            c.get("/api/v1/health/live?token=super-secret-query", headers=headers)
            c.get("/api/v1/health/live", headers=headers)
    finally:
        logger.removeHandler(handler)
    out = stream.getvalue()
    lines = [json.loads(line) for line in out.splitlines()]
    observed = [line for line in lines if line.get("event") == "transport_observed"]
    assert len(observed) == 1
    assert "x-forwarded-for" in observed[0]["details"]["proxy_headers"]
    assert observed[0]["details"]["peer"] in {"loopback", "private", "public"}
    for secret in ("198.51.100.9", "super-secret", "203.0.113.7"):
        assert secret not in out


def test_startup_warns_when_every_proxy_is_trusted(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    messages: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            messages.append(getattr(record, "event", ""))

    logger = logging.getLogger("ogk.transport")
    handler = Collect()
    logger.addHandler(handler)
    try:
        with external(load_app()):
            pass
    finally:
        logger.removeHandler(handler)
    assert "client_ip_unverified" in messages


# --- Approved scope: M0 health endpoints only (STG-4, STG-6, STG-7) ------------------------


def test_docs_are_disabled_by_default_in_staging(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OGK_EXPOSE_DOCS")
    with external(load_app()) as c:
        for path in ("/api/v1/docs", "/api/v1/openapi.json", "/docs/oauth2-redirect"):
            assert c.get(path).status_code == 404, path


@pytest.mark.parametrize("include_in_schema", [True, False], ids=["documented", "hidden"])
def test_routes_added_after_startup_checks_are_still_not_served(
    env: Path, include_in_schema: bool
) -> None:
    app = load_app()

    # Registered once startup has passed: before startup it would refuse startup (T257).
    with external(app) as c:

        @app.post("/api/v1/auth/login", include_in_schema=include_in_schema)
        def login() -> dict[str, str]:
            return {"token": "must never be reachable on staging"}

        response = c.post("/api/v1/auth/login", headers={"X-Forwarded-Proto": "https"})
    assert response.status_code == 404
    assert "token" not in response.text


def test_websockets_are_not_served_on_staging(env: Path) -> None:
    app = load_app()

    # Registered once startup has passed: before startup it would refuse startup (T257).
    with external(app) as c:

        @app.websocket("/api/v1/device/ws")
        async def device_socket(websocket: WebSocket) -> None:
            await websocket.accept()

        with (
            pytest.raises(WebSocketDisconnect) as refused,
            c.websocket_connect("/api/v1/device/ws"),
        ):
            pass
    assert refused.value.code == 1008


@pytest.mark.parametrize("include_in_schema", [True, False], ids=["documented", "hidden"])
def test_staging_refuses_to_start_with_a_business_route(
    env: Path, monkeypatch: pytest.MonkeyPatch, include_in_schema: bool
) -> None:
    """Deploying authentication or stateful features to staging fails loudly (STG-6)."""
    extra = APIRouter()

    @extra.post("/auth/login", include_in_schema=include_in_schema)
    def login() -> None:
        return None

    real = main_module.create_app

    def with_login(*args: Any, **kwargs: Any) -> FastAPI:
        application = real(*args, **kwargs)
        application.include_router(extra, prefix="/api/v1")
        return application

    monkeypatch.setattr(main_module, "create_app", with_login)
    with pytest.raises(StartupRefused, match="health"):
        load_app()
