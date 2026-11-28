"""Canonical JSON (RFC 8785 subset; research R-17).

Used for policy signing, audit hash chains, and request hashes. The rules match the Contract Pack
reference serializer (``scripts/contract_pack/make_vectors.py``) byte for byte: keys sorted by code
point, no insignificant whitespace, UTF-8, NFC strings within the BMP, integers within the I-JSON
safe range, no floats.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

MAX_SAFE_INT = 2**53 - 1  # I-JSON safe integer range (RFC 7493)
MAX_BMP_CODE_POINT = 0xFFFF  # code-point order equals UTF-16 order only within the BMP


class CanonicalJsonError(ValueError):
    """The value cannot be represented in the canonical subset."""


def canonical_json(value: Any) -> bytes:
    return _encode(value).encode("utf-8")


def _encode(value: Any) -> str:  # noqa: PLR0911 - one return per JSON type is clearest
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INT:
            raise CanonicalJsonError("integer outside the safe range")
        return str(value)
    if isinstance(value, float):
        raise CanonicalJsonError("floats are not allowed in canonical documents")
    if isinstance(value, str):
        return _encode_str(value)
    if isinstance(value, Mapping):
        if not all(isinstance(k, str) for k in value):
            raise CanonicalJsonError("object keys must be strings")
        items = sorted(value.items(), key=lambda kv: kv[0])
        return "{" + ",".join(_encode_str(k) + ":" + _encode(v) for k, v in items) + "}"
    if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        return "[" + ",".join(_encode(v) for v in value) + "]"
    raise CanonicalJsonError(f"unsupported type {type(value).__name__}")


def _encode_str(s: str) -> str:
    if unicodedata.normalize("NFC", s) != s:
        raise CanonicalJsonError("strings must be NFC-normalized")
    if any(ord(c) > MAX_BMP_CODE_POINT for c in s):
        raise CanonicalJsonError("non-BMP characters are not allowed")
    return json.dumps(s, ensure_ascii=False)
