"""The refused-WebSocket path through a real server writes no client address or credential.

Reproduces the staging finding: `ogk.asgi:app` under uvicorn trusting all forwarded headers,
as the managed platform does. Everything the server process writes is inspected. Loopback only;
all values are synthetic.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ogk.platform.security.keys_cli import generate_dev_keys

pytestmark = [pytest.mark.integration, pytest.mark.privacy, pytest.mark.req("NFR-005")]

HOST = "ogk-privacy.example.test"
CLIENTS = {
    "ipv6": "2001:db8:aaaa:bbbb:cccc:dddd:eeee:1",
    "ipv4": "203.0.113.7",
    "ipv4-mapped": "::ffff:198.51.100.9",
}
BEARER = "SYNTHETIC-BEARER-9f2c"
COOKIE = "SYNTHETIC-COOKIE-77ab"
TICKET = "SYNTHETIC-TICKET-1d1d"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _exchange(port: int, lines: list[str]) -> str:
    with socket.create_connection(("127.0.0.1", port), 10) as connection:
        connection.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        return connection.recv(400).split(b"\r\n")[0].decode(errors="replace")


@pytest.mark.parametrize("server_level", ["info", "debug", "trace"])
@pytest.mark.parametrize("websocket_backend", ["auto", "websockets"])
def test_refused_websocket_leaves_no_client_address_or_credential(
    tmp_path: Path, websocket_backend: str, server_level: str
) -> None:
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("OGK_")}
    env.update(
        generate_dev_keys(key_prefix="stg-"),
        OGK_ENV="staging",
        OGK_DEPLOYMENT_MODE="cloud",
        OGK_TLS_MODE="managed",
        OGK_ALLOWED_HOSTS=HOST,
        OGK_DATA_DIR=str(tmp_path / "data"),
        OGK_LOG_LEVEL="DEBUG",
        FORWARDED_ALLOW_IPS="*",
        PYTHONUNBUFFERED="1",
        PYTHONUTF8="1",
    )
    command = [sys.executable, "-m", "uvicorn", "ogk.asgi:app", "--host", "127.0.0.1"]
    command += ["--port", str(port), "--ws", websocket_backend, "--log-level", server_level]
    log_path = tmp_path / "server.log"
    statuses = []
    with log_path.open("w", encoding="utf-8") as log:
        # An empty directory: the server must never read a developer's .env file.
        server = subprocess.Popen(command, cwd=tmp_path, env=env, stdout=log, stderr=log)  # noqa: S603
        try:
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                assert server.poll() is None, log_path.read_text("utf-8")
                try:
                    socket.create_connection(("127.0.0.1", port), 0.2).close()
                    break
                except OSError:
                    time.sleep(0.2)
            for client in CLIENTS.values():
                credentials = [f"Authorization: Bearer {BEARER}", f"Cookie: ogk_session={COOKIE}"]
                forwarded = [f"X-Forwarded-For: {client}", "X-Forwarded-Proto: https"]
                statuses.append(
                    _exchange(
                        port,
                        [
                            f"GET /api/v1/device/ws?ticket={TICKET} HTTP/1.1",
                            f"Host: {HOST}",
                            "Connection: Upgrade",
                            "Upgrade: websocket",
                            "Sec-WebSocket-Version: 13",
                            "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==",
                            *forwarded,
                            *credentials,
                        ],
                    )
                )
                statuses.append(
                    _exchange(
                        port,
                        [
                            "GET /api/v1/health/live HTTP/1.1",
                            f"Host: {HOST}",
                            "Connection: close",
                            *forwarded,
                            *credentials,
                        ],
                    )
                )
            time.sleep(1.0)
        finally:
            server.terminate()
            server.wait(20)

    output = log_path.read_text(encoding="utf-8", errors="replace")
    assert statuses == ["HTTP/1.1 403 Forbidden", "HTTP/1.1 200 OK"] * len(CLIENTS)
    forbidden = [*CLIENTS.values(), "2001:db8", "198.51.100.9", BEARER, COOKIE, TICKET]
    leaked = {f: [line for line in output.splitlines() if f in line][:2] for f in forbidden}
    assert not {k: v for k, v in leaked.items() if v}

    # Diagnostics survive: the refusal, the migration, lifecycle events, and request correlation.
    records = [json.loads(line) for line in output.splitlines() if line.startswith('{"ts"')]
    messages = [r["msg"] for r in records]
    assert messages.count('[client] - "WebSocket /api/v1/device/ws" 403') == len(CLIENTS)
    assert any(m.startswith("Running upgrade ") for m in messages)
    assert any(r.get("event") == "startup" for r in records)
    requests = [r for r in records if r["logger"] == "ogk.request"]
    assert len(requests) == len(CLIENTS)
    assert all(r["request_id"] and r["path"] == "/api/v1/health/live" for r in requests)
