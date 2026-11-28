"""Synchronizer-token CSRF verification (Constitution VI; research R-08)."""

from __future__ import annotations

import hmac

from ogk.platform.security.tokens import TokenGenerator

CSRF_HEADER = "X-CSRF-Token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def csrf_matches(presented: str | None, expected_hash: bytes) -> bool:
    """Constant-time comparison of the presented token's hash with the session's stored hash."""
    if not presented:
        return False
    return hmac.compare_digest(TokenGenerator.hash_token(presented), expected_hash)
