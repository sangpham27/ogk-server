"""AES-256-GCM field encryption with key ids (research R-12, R-36).

Blob layout: ``version (1 byte) | key-id length (1 byte) | key id (ASCII) | nonce (12 bytes) |
ciphertext + tag``. The key id is length-prefixed so ids such as ``k1`` or ``2026-q4`` are
supported. The associated data is the ``table.column`` name, so a ciphertext cannot be moved to
another column.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

FORMAT_VERSION = 1
NONCE_BYTES = 12
KEY_BYTES = 32
MAX_KEY_ID_LEN = 255
HEADER_BYTES = 2  # version byte + key-id length byte
TAG_BYTES = 16


class CipherError(Exception):
    """Encryption or decryption failed. Never contains plaintext or key material."""


class FieldCipher:
    def __init__(self, keys: Mapping[str, bytes], active_key_id: str) -> None:
        if active_key_id not in keys:
            raise CipherError("active key id is not configured")
        for key_id, key in keys.items():
            if len(key) != KEY_BYTES:
                raise CipherError(f"key {key_id!r} must be {KEY_BYTES} bytes")
            if not key_id or len(key_id.encode()) > MAX_KEY_ID_LEN or not key_id.isascii():
                raise CipherError("key ids must be 1-255 ASCII characters")
        self._keys = {k: AESGCM(v) for k, v in keys.items()}
        self._active = active_key_id

    @property
    def active_key_id(self) -> str:
        return self._active

    def encrypt(self, plaintext: str | bytes, *, aad: str) -> bytes:
        data = plaintext.encode("utf-8") if isinstance(plaintext, str) else plaintext
        nonce = os.urandom(NONCE_BYTES)
        key_id = self._active.encode("ascii")
        ct = self._keys[self._active].encrypt(nonce, data, aad.encode("utf-8"))
        return bytes([FORMAT_VERSION, len(key_id)]) + key_id + nonce + ct

    def decrypt(self, blob: bytes, *, aad: str) -> bytes:
        key_id, nonce, ct = self._split(blob)
        key = self._keys.get(key_id)
        if key is None:
            raise CipherError("ciphertext key id is not configured")
        try:
            return key.decrypt(nonce, ct, aad.encode("utf-8"))
        except InvalidTag:
            raise CipherError("ciphertext failed authentication") from None

    def decrypt_str(self, blob: bytes, *, aad: str) -> str:
        return self.decrypt(blob, aad=aad).decode("utf-8")

    def key_id_of(self, blob: bytes) -> str:
        return self._split(blob)[0]

    @staticmethod
    def _split(blob: bytes) -> tuple[str, bytes, bytes]:
        if len(blob) < HEADER_BYTES or blob[0] != FORMAT_VERSION:
            raise CipherError("unsupported ciphertext format")
        id_len = blob[1]
        start = HEADER_BYTES + id_len
        if len(blob) < start + NONCE_BYTES + TAG_BYTES:
            raise CipherError("truncated ciphertext")
        key_id = blob[HEADER_BYTES:start].decode("ascii", errors="strict")
        return key_id, blob[start : start + NONCE_BYTES], blob[start + NONCE_BYTES :]
