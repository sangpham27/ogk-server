"""Client IP behind a reverse proxy (research R-09, R-14 / finding C1; FR-073a, NFR-004).

``X-Forwarded-For`` is honored only when the direct peer is listed in ``OGK_TRUSTED_PROXIES``;
from any other source it is ignored and the peer address is recorded. ``ogk serve`` turns on
uvicorn's proxy handling only for the same list, so uvicorn never rewrites the client first.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import pytest
import uvicorn
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from ogk.cli import main
from ogk.platform.security.keys_cli import generate_dev_keys
from ogk.platform.web.middleware import install_middleware
from ogk.platform.web.request_context import RequestContext, get_request_context

pytestmark = [pytest.mark.integration, pytest.mark.req("NFR-004", "FR-073a")]

CLIENT = "203.0.113.9"  # documentation range (RFC 5737)
SPOOFED = "198.51.100.1"
PROXY = "10.0.0.1"


def _app(trusted: list[str]) -> FastAPI:
    app = FastAPI()
    install_middleware(app, trusted_proxies=trusted, max_body_bytes=1024)

    @app.get("/ctx")
    def ctx(c: Annotated[RequestContext, Depends(get_request_context)]) -> dict[str, Any]:
        return {"ip": c.client_ip}

    return app


def _ip(trusted: list[str], peer: str, forwarded_for: str) -> str | None:
    client = TestClient(_app(trusted), base_url="https://testserver", client=(peer, 40000))
    response = client.get("/ctx", headers={"X-Forwarded-For": forwarded_for})
    assert response.status_code == 200
    value: str | None = response.json()["ip"]
    return value


def test_forwarded_ip_from_an_untrusted_peer_is_ignored_when_no_proxy_is_trusted() -> None:
    assert _ip([], CLIENT, SPOOFED) == CLIENT


def test_forwarded_ip_from_a_peer_that_is_not_the_trusted_proxy_is_ignored() -> None:
    assert _ip([PROXY], CLIENT, SPOOFED) == CLIENT


def test_forwarded_ip_from_the_trusted_proxy_is_used() -> None:
    assert _ip([PROXY], PROXY, CLIENT) == CLIENT


def test_a_client_cannot_prepend_an_address_through_the_trusted_proxy() -> None:
    # The proxy appends the real client; the rightmost untrusted hop wins, not the first entry.
    assert _ip([PROXY], PROXY, f"{SPOOFED}, {CLIENT}") == CLIENT


def _serve_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trusted: str) -> uvicorn.Config:
    monkeypatch.chdir(tmp_path)  # never read the developer's .env
    for name, value in generate_dev_keys().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("OGK_ENV", "development")
    monkeypatch.setenv("OGK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OGK_CONSENT_TEXT_VERSION", "v1")
    monkeypatch.setenv("OGK_TRUSTED_PROXIES", trusted)
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    configs: list[uvicorn.Config] = []
    monkeypatch.setattr(
        uvicorn.Server, "run", lambda self, sockets=None: configs.append(self.config)
    )
    assert main(["serve"]) == 0
    return configs[0]


def test_serve_without_trusted_proxies_never_lets_uvicorn_rewrite_the_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _serve_config(tmp_path, monkeypatch, "")
    assert config.proxy_headers is False
    assert not isinstance(config.loaded_app, ProxyHeadersMiddleware)


def test_serve_trusts_forwarded_headers_only_from_the_listed_proxies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _serve_config(tmp_path, monkeypatch, f"{PROXY},10.0.0.2")
    assert config.proxy_headers is True
    assert isinstance(config.loaded_app, ProxyHeadersMiddleware)
    assert config.forwarded_allow_ips == f"{PROXY},10.0.0.2"
