"""The device fingerprint the agent sends (R-10). Kept only as ``HMAC(index_key, fingerprint)``."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from ogk.shared.domain.errors import InvalidValue

MIN_LENGTH = 16
MAX_LENGTH = 128


@dataclass(frozen=True, slots=True)
class Fingerprint:
    value: str = dataclasses.field(repr=False)

    def __post_init__(self) -> None:
        if not MIN_LENGTH <= len(self.value) <= MAX_LENGTH or not self.value.strip():
            raise InvalidValue("device_fingerprint", "LENGTH_16_TO_128")
