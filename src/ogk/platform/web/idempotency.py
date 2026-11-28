"""Persisted API idempotency helpers (research R-31; NFR-016).

The key and the request hash are stored on the created row by the owning module. A replay with the
same key and body returns 200 with the current resource and ``Idempotent-Replayed: true``; the same
key with a different body is rejected with 422 ``IDEMPOTENCY_KEY_REUSED``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from collections.abc import Mapping
from typing import Any

from ogk.platform.web.errors import ApiError

REPLAY_HEADER = "Idempotent-Replayed"
HEADER = "Idempotency-Key"


class IdempotencyKeyReused(ApiError):
    def __init__(self) -> None:
        super().__init__(
            422,
            "IDEMPOTENCY_KEY_REUSED",
            "This Idempotency-Key was already used with a different request body.",
            details=[{"field": HEADER, "issue": "IDEMPOTENCY_KEY_REUSED"}],
        )


class InvalidIdempotencyKey(ApiError):
    def __init__(self) -> None:
        super().__init__(
            422,
            "VALIDATION_FAILED",
            "Idempotency-Key must be a UUID.",
            details=[{"field": HEADER, "issue": "MUST_BE_UUID"}],
        )


def parse_key(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise InvalidIdempotencyKey() from None


def request_hash(body: Mapping[str, Any] | None) -> bytes:
    """SHA-256 of the canonically ordered JSON body (key order does not matter)."""
    payload = json.dumps(body or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).digest()


def check_replay(stored_hash: bytes | None, incoming_hash: bytes) -> None:
    if stored_hash is None or not hmac.compare_digest(stored_hash, incoming_hash):
        raise IdempotencyKeyReused()
