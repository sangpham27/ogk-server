"""Keyset pagination with integrity-protected opaque cursors (research R-27; Constitution XIV)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Annotated, Any

from fastapi import Query

from ogk.platform.web.errors import ApiError

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
MAC_BYTES = 16


class InvalidCursor(ApiError):
    def __init__(self) -> None:
        super().__init__(
            422,
            "INVALID_CURSOR",
            "The pagination cursor is invalid.",
            details=[{"field": "cursor", "issue": "INVALID_CURSOR"}],
        )


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class CursorCodec:
    def __init__(self, key: bytes) -> None:
        self._key = key

    def _mac(self, payload: bytes) -> bytes:
        return hmac.new(self._key, payload, hashlib.sha256).digest()[:MAC_BYTES]

    def encode(self, position: dict[str, Any]) -> str:
        payload = json.dumps(position, separators=(",", ":"), sort_keys=True).encode()
        return _b64e(payload + self._mac(payload))

    def decode(self, cursor: str) -> dict[str, Any]:
        try:
            raw = _b64d(cursor)
        except (ValueError, TypeError):
            raise InvalidCursor() from None
        payload, mac = raw[:-MAC_BYTES], raw[-MAC_BYTES:]
        if len(raw) <= MAC_BYTES or not hmac.compare_digest(mac, self._mac(payload)):
            raise InvalidCursor()
        try:
            value = json.loads(payload)
        except ValueError:
            raise InvalidCursor() from None
        if not isinstance(value, dict):
            raise InvalidCursor()
        return value


Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
Cursor = Annotated[str | None, Query(max_length=512)]
