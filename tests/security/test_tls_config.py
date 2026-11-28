"""TLS configuration (T028; research R-13; NFR-001)."""

from __future__ import annotations

import ssl
from pathlib import Path

import pytest

from ogk.platform.security.tls import TlsConfigError, build_server_ssl_context

pytestmark = [pytest.mark.security, pytest.mark.req("NFR-001")]

TLS = Path(__file__).resolve().parents[2] / "docs/contract-pack/v1/tls"


def test_context_enforces_tls_1_2_minimum() -> None:
    ctx = build_server_ssl_context(TLS / "server-current.crt", TLS / "server-current.key")
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert ctx.protocol == ssl.PROTOCOL_TLS_SERVER
    assert ctx.options & ssl.OP_NO_COMPRESSION


def test_missing_material_is_refused(tmp_path: Path) -> None:
    with pytest.raises(TlsConfigError):
        build_server_ssl_context(tmp_path / "nope.crt", tmp_path / "nope.key")


def test_mismatched_key_is_refused() -> None:
    with pytest.raises(TlsConfigError):
        build_server_ssl_context(TLS / "server-current.crt", TLS / "server-backup.key")
