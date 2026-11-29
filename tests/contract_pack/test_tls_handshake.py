"""The test TLS fixtures work with strict certificate verification (research R-13, R-35)."""

from __future__ import annotations

import socket
import ssl
import threading
from pathlib import Path

import pytest

from ogk.platform.security.tls import build_server_ssl_context

pytestmark = [pytest.mark.security, pytest.mark.req("NFR-001")]

TLS = Path(__file__).resolve().parents[2] / "docs/contract-pack/v1/tls"


@pytest.mark.parametrize("role", ["current", "backup"])
def test_strict_client_completes_a_handshake(role: str) -> None:
    server_ctx = build_server_ssl_context(TLS / f"server-{role}.crt", TLS / f"server-{role}.key")
    client_ctx = ssl.create_default_context(cafile=str(TLS / "test-ca.crt"))
    client_ctx.verify_flags |= ssl.VERIFY_X509_STRICT  # default from Python 3.13
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(10)

        def serve() -> None:
            conn, _ = listener.accept()
            try:
                server_ctx.wrap_socket(conn, server_side=True).close()
            except OSError:
                conn.close()

        thread = threading.Thread(target=serve)
        thread.start()
        try:
            with (
                socket.create_connection(listener.getsockname(), timeout=10) as raw,
                client_ctx.wrap_socket(raw, server_hostname="localhost") as tls,
            ):
                assert tls.version() in {"TLSv1.2", "TLSv1.3"}
        finally:
            thread.join(10)
