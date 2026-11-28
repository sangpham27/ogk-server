"""Server TLS context: TLS 1.2 minimum, modern ciphers (Constitution IX; research R-13)."""

from __future__ import annotations

import ssl
from pathlib import Path

# ECDHE + AEAD suites only for TLS 1.2; TLS 1.3 suites are fixed by OpenSSL and all strong.
TLS12_CIPHERS = "ECDHE+AESGCM:ECDHE+CHACHA20:!aNULL:!eNULL:!MD5:!RC4:!3DES"


class TlsConfigError(Exception):
    """TLS material missing or invalid. Never includes key contents."""


def build_server_ssl_context(cert_file: Path, key_file: Path) -> ssl.SSLContext:
    if not Path(cert_file).is_file() or not Path(key_file).is_file():
        raise TlsConfigError("TLS certificate or key file not found")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers(TLS12_CIPHERS)
    ctx.options |= ssl.OP_NO_COMPRESSION | ssl.OP_CIPHER_SERVER_PREFERENCE
    try:
        ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    except (ssl.SSLError, OSError):
        raise TlsConfigError(
            "TLS certificate and key could not be loaded or do not match"
        ) from None
    return ctx
