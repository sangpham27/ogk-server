"""Opaque 256-bit tokens; only their SHA-256 is ever stored (research R-08, R-10)."""

from __future__ import annotations

import hashlib
import hmac
import secrets

TOKEN_BYTES = 32  # 256 bits of entropy


class TokenGenerator:
    def new_token(self) -> str:
        return secrets.token_urlsafe(TOKEN_BYTES)

    @staticmethod
    def hash_token(token: str) -> bytes:
        return hashlib.sha256(token.encode("utf-8")).digest()


def constant_time_equals(a: bytes, b: bytes) -> bool:
    return hmac.compare_digest(a, b)
