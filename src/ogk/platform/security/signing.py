"""Ed25519 policy signing (research R-16, ADR-0008). Agents hold only the public key."""

from __future__ import annotations

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_pem_private_key,
)


class PolicySigner:
    def __init__(self, private_key_pem: str, key_id: str) -> None:
        key = load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("policy signing key must be Ed25519")
        self._key = key
        self.key_id = key_id

    def sign(self, data: bytes) -> bytes:
        return self._key.sign(data)

    def public_key_raw(self) -> bytes:
        return self._key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def verify_signature(public_key_raw: bytes, signature: bytes, data: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(public_key_raw).verify(signature, data)
    except (InvalidSignature, ValueError):
        return False
    return True
