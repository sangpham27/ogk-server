"""Generate Contract Pack v1 Ed25519 golden vectors (research R-17, R-35).

TEST-ONLY. The signing key below is derived from a fixed, public seed so the vectors are
reproducible. It must never be used outside tests and fixtures. Production signing keys come
from ``OGK_POLICY_SIGNING_KEY`` and are never part of the Contract Pack.

Usage:  uv run python scripts/contract_pack/make_vectors.py [--check]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
import unicodedata
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

OUT = Path(__file__).resolve().parents[2] / "docs" / "contract-pack" / "v1" / "vectors"

# Public, intentionally well-known seed: SHA-256 of a descriptive label. TEST-ONLY.
TEST_SEED = hashlib.sha256(b"OpenGuard Kids Contract Pack v1 TEST-ONLY signing key").digest()
TEST_KEY_ID = "test-k1"
MAX_SAFE_INT = 2**53 - 1  # I-JSON safe integer range (RFC 7493)
MAX_BMP_CODE_POINT = 0xFFFF  # sorting by code point equals UTF-16 order only within the BMP


class CanonicalJsonError(ValueError):
    """Raised when a value cannot be represented in the canonical JSON subset."""


def canonical_json(value: Any) -> bytes:
    """Serialize ``value`` to canonical JSON bytes (RFC 8785 subset used by OpenGuard Kids).

    Rules: objects sorted by key code point, no insignificant whitespace, UTF-8, strings must be
    NFC-normalized and contain only BMP characters, integers within the I-JSON safe range,
    floats forbidden. Arrays keep the caller's order (callers sort them explicitly).
    """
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
    if isinstance(value, list | tuple):
        return "[" + ",".join(_encode(v) for v in value) + "]"
    if isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise CanonicalJsonError("object keys must be strings")
        items = sorted(value.items(), key=lambda kv: kv[0])
        return "{" + ",".join(_encode_str(k) + ":" + _encode(v) for k, v in items) + "}"
    raise CanonicalJsonError(f"unsupported type {type(value).__name__}")


def _encode_str(s: str) -> str:
    if unicodedata.normalize("NFC", s) != s:
        raise CanonicalJsonError("strings must be NFC-normalized")
    if any(ord(c) > MAX_BMP_CODE_POINT for c in s):
        raise CanonicalJsonError("non-BMP characters are not allowed")
    return json.dumps(s, ensure_ascii=False)


def test_private_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(TEST_SEED)


def public_key_b64() -> str:
    raw = test_private_key().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def sample_document(**overrides: Any) -> dict[str, Any]:
    """A complete effective-policy document (agent-sync-protocol.md §5)."""
    doc: dict[str, Any] = {
        "schema": "ogk.policy/1",
        "device_id": "6f1c2a8e-4d3b-4c5a-9e7f-1a2b3c4d5e6f",
        "child_id": "2b4d6f80-1a3c-4e5f-8a9b-0c1d2e3f4a5b",
        "effective_revision": 43,
        "source": {
            "policy_id": "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d",
            "scope": "DEVICE",
            "version": 7,
        },
        "classification_revision": 12,
        "exemption_revision": 3,
        "issued_at": "2026-11-29T08:15:00.000Z",
        "time_zone": "Asia/Ho_Chi_Minh",
        "screen_time": {
            "weekday_quota_min": 120,
            "weekend_quota_min": 180,
            "warning_thresholds_min": [10, 5, 1],
            "grace_period_sec": 60,
            # Mon-Sun: permitted 07:00-21:00 (slots 14..41) every day.
            "schedule_slots": ("0" * 14 + "1" * 28 + "0" * 6) * 7,
        },
        "applications": [
            {
                "action": "BLOCK",
                "match_type": "EXE_NAME",
                "value": "game.exe",
                "reason": "Gaming is blocked on school days",
            },
        ],
        "domains": [
            {
                "action": "BLOCK",
                "domain": "videos.example",
                "include_subdomains": True,
                "reason": "Video site blocked",
            },
        ],
        "categories": {
            "AGE_INAPPROPRIATE": {"action": "BLOCK", "domains": ["adult.example"]},
            "EDUCATION": {"action": "ALLOW", "domains": ["learn.example"]},
            "ENTERTAINMENT": {"action": "ALLOW", "domains": []},
            "GAMING": {"action": "ALLOW", "domains": []},
            "SOCIAL_NETWORKING": {"action": "ALLOW", "domains": []},
            "UNCLASSIFIED": {"action": "ALLOW", "domains": []},
        },
        "safesearch_enabled": True,
        "exemptions": [
            {
                "kind": "DOMAIN",
                "value": "emergency.example",
                "include_subdomains": True,
                "purpose": "EMERGENCY",
            },
            {
                "kind": "DOMAIN",
                "value": "education.example",
                "include_subdomains": True,
                "purpose": "EDUCATION",
            },
        ],
        "precedence": [  # Contract Pack v1.4.0: time limits are absolute
            "EXEMPTION",
            "LOCK_COMMAND",
            "SCHEDULE_OR_QUOTA",
            "ALLOW_RULE",
            "BLOCK_RULE",
            "CATEGORY_BLOCK",
            "DEFAULT_ALLOW",
        ],
    }
    doc.update(overrides)
    return doc


def build_vectors() -> dict[str, Any]:
    key = test_private_key()
    vectors: list[dict[str, Any]] = []

    def add(name: str, doc: dict[str, Any], expect: str, note: str, tamper: bool = False) -> None:
        data = canonical_json(doc)
        sig = key.sign(data)
        if tamper:  # change one byte after signing: verification must fail
            data = data.replace(b'"weekday_quota_min":120', b'"weekday_quota_min":999')
        vectors.append(
            {
                "name": name,
                "note": note,
                "expect": expect,
                "document": json.loads(data.decode("utf-8")),
                "canonical_b64": b64(data),
                "sha256_hex": hashlib.sha256(data).hexdigest(),
                "signature_b64": b64(sig),
            }
        )

    add("policy-basic", sample_document(), "accept", "Complete document; signature verifies.")
    add(
        "policy-unicode-reason",
        sample_document(
            applications=[
                {
                    "action": "BLOCK",
                    "match_type": "EXE_NAME",
                    "value": "game.exe",
                    "reason": "Không chơi game vào ngày đi học",
                }
            ]
        ),
        "accept",
        "NFC Vietnamese text must serialize as raw UTF-8, not \\u escapes.",
    )
    add(
        "policy-revision-42",
        sample_document(effective_revision=42),
        "accept-then-ignore",
        "Anti-rollback: after applying revision 43, an agent must ignore revision 42.",
    )
    add(
        "policy-tampered",
        sample_document(),
        "reject-signature",
        "Document bytes changed after signing; signature verification must fail.",
        tamper=True,
    )
    add(
        "policy-wrong-device",
        sample_document(device_id="00000000-0000-4000-8000-000000000000"),
        "reject-device",
        "Valid signature, but device_id differs from the agent's own id.",
    )
    # Contract Pack v1.3.10 (additive; the vectors above are unchanged): every category carries
    # a sorted domain list as compiled from a classification dataset (R-52). UNCLASSIFIED is
    # blocked and lists nothing: it blocks every domain in no list. The rules are the two
    # precedence examples of US4.15: both hosts are allowed (ALLOW_RULE beats CATEGORY_BLOCK and
    # BLOCK_RULE).
    add(
        "policy-populated-categories",
        sample_document(
            classification_revision=1,
            domains=[
                {
                    "action": "ALLOW",
                    "domain": "example.com",
                    "include_subdomains": True,
                    "reason": "Allowed with its subdomains",
                },
                {
                    "action": "ALLOW",
                    "domain": "vn.example-game.example",
                    "include_subdomains": False,
                    "reason": "Allowed although its category is blocked",
                },
                {
                    "action": "BLOCK",
                    "domain": "ads.example.com",
                    "include_subdomains": False,
                    "reason": "Blocked, but the allow rule for example.com wins",
                },
            ],
            categories={
                "AGE_INAPPROPRIATE": {
                    "action": "BLOCK",
                    "domains": ["adult-one.example", "adult-two.example"],
                },
                "EDUCATION": {"action": "ALLOW", "domains": ["learn.example", "school.example"]},
                "ENTERTAINMENT": {
                    "action": "ALLOW",
                    "domains": ["movies.example", "music.example"],
                },
                "GAMING": {
                    "action": "BLOCK",
                    "domains": ["example-game.example", "play.example"],
                },
                "SOCIAL_NETWORKING": {
                    "action": "BLOCK",
                    "domains": ["chat.example", "friends.example"],
                },
                "UNCLASSIFIED": {"action": "BLOCK", "domains": []},
            },
        ),
        "accept",
        "Populated categories, both actions, UNCLASSIFIED blocked; every category domain covers "
        "its subdomains; ALLOW_RULE beats CATEGORY_BLOCK and BLOCK_RULE.",
    )
    return {
        "schema": "ogk.contract-pack.vectors/1",
        "warning": "TEST-ONLY key derived from a public seed. Never trust this key in production.",
        "algorithm": "Ed25519 over canonical JSON bytes (agent-sync-protocol.md §5)",
        "signing_key_id": TEST_KEY_ID,
        "public_key_b64": public_key_b64(),
        "agent_device_id": sample_document()["device_id"],
        "vectors": vectors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the committed vectors differ")
    args = parser.parse_args()
    content = json.dumps(build_vectors(), ensure_ascii=False, indent=2) + "\n"
    target = OUT / "policy-vectors.json"
    if args.check:
        if not target.exists() or target.read_text(encoding="utf-8") != content:
            print("policy-vectors.json is out of date; run make_vectors.py", file=sys.stderr)
            return 1
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
