"""Argon2id password hashing (Constitution VI; research R-09)."""

from __future__ import annotations

import argon2
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

DEFAULT_TIME_COST = 3
DEFAULT_MEMORY_KIB = 64 * 1024  # 64 MiB
DEFAULT_PARALLELISM = 2


class PasswordHasher:
    def __init__(
        self,
        time_cost: int = DEFAULT_TIME_COST,
        memory_cost: int = DEFAULT_MEMORY_KIB,
        parallelism: int = DEFAULT_PARALLELISM,
    ) -> None:
        self._hasher = argon2.PasswordHasher(
            time_cost=time_cost,
            memory_cost=memory_cost,
            parallelism=parallelism,
            type=argon2.Type.ID,
        )
        # Pre-computed hash used to equalize timing for unknown accounts (research R-09).
        self._dummy = self._hasher.hash("dummy-password-for-timing-parity")

    def hash(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(password_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        return self._hasher.check_needs_rehash(password_hash)

    def dummy_verify(self, password: str) -> bool:
        """Run a full verification against a dummy hash; always returns False."""
        self.verify(self._dummy, password + "\x00")
        return False
