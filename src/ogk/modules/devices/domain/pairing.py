"""Pairing codes and the codes issued to parents (data-model.md §3.3; FR-016 - FR-018, FR-016a).

A pairing code is 8 Crockford Base32 characters from the ``secrets`` module (32^8, about
1.1 x 10^12 codes). It is shown once as ``XXXX-XXXX`` and accepted in any letter case, with or
without the dash. The server keeps only a keyed hash of it. An issued code records the parent's
consent: the time of the request and the consent text version acknowledged with it.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
import secrets
import uuid
from dataclasses import dataclass

from ogk.shared.domain.errors import DomainError

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford Base32: no I, L, O, U
CODE_LENGTH = 8
CODE_LIFETIME = dt.timedelta(minutes=10)
MAX_ACTIVE_CODES = 3  # unused, unexpired, unrevoked codes per parent, across children
_TYPED = re.compile(rf"[{ALPHABET}]{{4}}-?[{ALPHABET}]{{4}}")


class PairingCodeInvalid(DomainError):
    """Unknown, expired, used, and malformed codes all look the same (US2.6)."""

    code = "PAIRING_CODE_INVALID"
    message = "The pairing code is not valid. Request a new code and try again."


@dataclass(frozen=True, slots=True)
class PairingCode:
    """The canonical form: 8 characters, upper case, no dash. Never printed in a ``repr``."""

    value: str = dataclasses.field(repr=False)

    def __post_init__(self) -> None:
        if len(self.value) != CODE_LENGTH or not set(self.value) <= set(ALPHABET):
            raise PairingCodeInvalid()

    @classmethod
    def generate(cls) -> PairingCode:
        return cls("".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH)))

    @classmethod
    def parse(cls, typed: str) -> PairingCode:
        """Accept any letter case, with or without the dash, ignoring surrounding spaces."""
        text = typed.strip().upper()
        if not text.isascii() or not _TYPED.fullmatch(text):
            raise PairingCodeInvalid()
        return cls(text.replace("-", ""))

    @property
    def display(self) -> str:
        return f"{self.value[:4]}-{self.value[4:]}"


@dataclass(frozen=True, slots=True)
class EnrollmentCode:
    """A code issued to a parent for one child. Usable once, for 10 minutes, unless revoked."""

    id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    code_hash: bytes = dataclasses.field(repr=False)
    consent_text_version: str
    consent_at: dt.datetime
    created_at: dt.datetime
    expires_at: dt.datetime
    consumed_at: dt.datetime | None = None
    consumed_device_id: uuid.UUID | None = None
    revoked_at: dt.datetime | None = None

    @classmethod
    def issue(
        cls,
        *,
        code_id: uuid.UUID,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        code_hash: bytes,
        consent_text_version: str,
        now: dt.datetime,
    ) -> EnrollmentCode:
        """Consent is given with the request, so its time is the issue time (FR-019)."""
        if not consent_text_version:
            raise ValueError("a code is issued only with the parent's consent")
        return cls(
            id=code_id,
            parent_id=parent_id,
            child_id=child_id,
            code_hash=code_hash,
            consent_text_version=consent_text_version,
            consent_at=now,
            created_at=now,
            expires_at=now + CODE_LIFETIME,
        )

    def is_usable(self, now: dt.datetime) -> bool:
        """Unused, not revoked, and before ``expires_at`` (the first invalid instant)."""
        return self.consumed_at is None and self.revoked_at is None and now < self.expires_at

    def consume(self, now: dt.datetime, device_id: uuid.UUID) -> EnrollmentCode:
        if not self.is_usable(now):
            raise PairingCodeInvalid()
        return dataclasses.replace(self, consumed_at=now, consumed_device_id=device_id)
