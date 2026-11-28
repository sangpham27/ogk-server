"""HMAC-SHA256 blind indexes for lookups on encrypted or secret values (research R-12)."""

from __future__ import annotations

import hashlib
import hmac


class BlindIndexer:
    def __init__(self, key: bytes) -> None:
        if len(key) < 32:  # noqa: PLR2004 - HMAC-SHA256 key must be at least its output size
            raise ValueError("index key must be at least 32 bytes")
        self._key = key

    def index(self, value: str) -> bytes:
        return hmac.new(self._key, value.encode("utf-8"), hashlib.sha256).digest()

    def email_index(self, email: str) -> bytes:
        """Index of a normalized e-mail address (trimmed, case-folded)."""
        return self.index(email.strip().casefold())
