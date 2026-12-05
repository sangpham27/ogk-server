"""External ASGI entrypoint ``ogk.asgi:app`` (research R-02, R-13; Constitution IX, XV).

An external ASGI server owns the socket, so the application cannot verify TLS. The adapter keeps
the rule ``ogk serve`` enforces: without verifiable TLS, only development on loopback is served.
Everything else fails closed.
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ogk.platform.config import ConfigError
from ogk.platform.instance import RESTORE_MARKER, StartupRefused, acquire_instance_lock
from ogk.platform.security.keys_cli import generate_dev_keys
from tests._support.db import migrate

pytestmark = [pytest.mark.integration, pytest.mark.req("NFR-001", "NFR-009")]

ROOT = Path(__file__).resolve().parents[3]
LOOPBACK = ("127.0.0.1", 50000)
CONTRACT_TLS = ROOT / "docs/contract-pack/v1/tls"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A clean development environment that can never read the developer's ``.env``."""
    for name in [n for n in os.environ if n.startswith("OGK_") or n == "WEB_CONCURRENCY"]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    for name, value in generate_dev_keys().items():
        monkeypatch.setenv(name, value)
    data = tmp_path / "data"
    monkeypatch.setenv("OGK_ENV", "development")
    monkeypatch.setenv("OGK_DATA_DIR", str(data))
    monkeypatch.setenv("OGK_CONSENT_TEXT_VERSION", "v1")
    sys.modules.pop("ogk.asgi", None)
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield data
    sys.modules.pop("ogk.asgi", None)
    root.handlers, root.level = handlers, level
    logging.getLogger("uvicorn.access").disabled = False


def load() -> ModuleType:
    return importlib.import_module("ogk.asgi")


def client(
    app: Any, *, base_url: str = "http://localhost:8000", peer: tuple[str, int] = LOOPBACK
) -> TestClient:
    return TestClient(app, base_url=base_url, client=peer)


def _startup(app: Any) -> None:
    with client(app):
        pass


def test_pyproject_entrypoint_names_an_importable_fastapi_app(env: Path) -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    module_name, _, attribute = config["tool"]["fastapi"]["entrypoint"].partition(":")
    assert isinstance(getattr(importlib.import_module(module_name), attribute), FastAPI)


def test_main_module_stays_a_factory_without_import_side_effects(env: Path) -> None:
    assert not hasattr(importlib.import_module("ogk.main"), "app")


def test_lifespan_runs_guard_logging_and_health(env: Path) -> None:
    migrate(env / "ogk.sqlite3")
    with client(load().app) as c:
        assert c.get("/api/v1/health/ready").json() == {"status": "ok"}
        with pytest.raises(StartupRefused):
            acquire_instance_lock(env).acquire()  # held by the running application
        formatters = {type(h.formatter).__name__ for h in logging.getLogger().handlers}
        assert "JsonFormatter" in formatters
    with acquire_instance_lock(env):
        pass  # released on shutdown


@pytest.mark.parametrize("value", [None, "production", "testing"])
def test_refuses_unless_development_is_set_explicitly(
    env: Path, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("OGK_ENV")  # the silent "development" default must not apply
    else:
        monkeypatch.setenv("OGK_ENV", value)
    if value == "production":
        # Even with readable TLS files: this server would never use them.
        monkeypatch.setenv("OGK_TLS_CERT", str(CONTRACT_TLS / "server-current.crt"))
        monkeypatch.setenv("OGK_TLS_KEY", str(CONTRACT_TLS / "server-current.key"))
    with pytest.raises(StartupRefused, match="ogk serve"):
        load()


def test_production_without_tls_material_still_fails_config_validation(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OGK_ENV", "production")
    with pytest.raises(ConfigError, match="TLS"):
        load()


def test_missing_secret_fails_closed_without_echoing_others(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index_key = os.environ["OGK_INDEX_KEY"]
    monkeypatch.delenv("OGK_DATA_KEYS")
    with pytest.raises(ConfigError, match="data_keys") as error:
        load()
    assert index_key not in str(error.value)


def test_unmigrated_database_refuses_startup_and_releases_the_lock(env: Path) -> None:
    app = load().app
    with pytest.raises(StartupRefused, match="migration"):
        _startup(app)
    with acquire_instance_lock(env):
        pass


def test_restore_marker_refuses_startup(env: Path) -> None:
    migrate(env / "ogk.sqlite3")
    (env / RESTORE_MARKER).write_text("pending", encoding="utf-8")
    app = load().app
    with pytest.raises(StartupRefused, match="restore"):
        _startup(app)


def test_second_instance_is_refused(env: Path) -> None:
    migrate(env / "ogk.sqlite3")
    app = load().app
    with acquire_instance_lock(env), pytest.raises(StartupRefused, match="lock"):
        _startup(app)


def test_extra_workers_are_refused(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    migrate(env / "ogk.sqlite3")
    app = load().app
    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    with pytest.raises(StartupRefused, match="WEB_CONCURRENCY"):
        _startup(app)


@pytest.mark.parametrize(
    ("peer", "base_url", "headers"),
    [
        (("203.0.113.7", 4000), "http://localhost:8000", {}),
        (("10.0.0.5", 4000), "http://localhost:8000", {}),
        (LOOPBACK, "http://ogk.fastapicloud.dev", {}),
        (LOOPBACK, "http://localhost:8000", {"X-Forwarded-For": "127.0.0.1"}),
        (LOOPBACK, "http://localhost:8000", {"X-Forwarded-Proto": "https"}),
        (LOOPBACK, "http://localhost:8000", {"Forwarded": "for=127.0.0.1"}),
        (LOOPBACK, "http://localhost:8000", {"CF-Connecting-IP": "203.0.113.7"}),
    ],
    ids=["public-peer", "private-peer", "public-host", "xff-spoof", "xfp", "forwarded", "cf"],
)
def test_non_loopback_or_proxied_requests_are_refused(
    env: Path, peer: tuple[str, int], base_url: str, headers: dict[str, str]
) -> None:
    migrate(env / "ogk.sqlite3")
    with client(load().app, base_url=base_url, peer=peer) as c:
        response = c.get("/api/v1/health/live", headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "TRANSPORT_NOT_ALLOWED"
    assert response.json()["error"]["request_id"]


@pytest.mark.parametrize("base_url", ["http://127.0.0.1:8000", "http://localhost"])
def test_loopback_hosts_are_served(env: Path, base_url: str) -> None:
    migrate(env / "ogk.sqlite3")
    with client(load().app, base_url=base_url) as c:
        assert c.get("/api/v1/health/live").status_code == 200


def test_ipv6_loopback_is_served(env: Path) -> None:
    migrate(env / "ogk.sqlite3")
    with client(load().app, peer=("::1", 4000)) as c:
        assert c.get("/api/v1/health/live", headers={"Host": "[::1]:8000"}).status_code == 200


def test_non_loopback_websocket_is_closed_with_policy_violation(env: Path) -> None:
    migrate(env / "ogk.sqlite3")
    with (
        client(load().app, peer=("203.0.113.7", 4000)) as c,
        pytest.raises(WebSocketDisconnect) as refused,
        c.websocket_connect("/api/v1/x"),
    ):
        pass
    assert refused.value.code == 1008
