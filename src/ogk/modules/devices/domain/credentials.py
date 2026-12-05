"""Device credentials: opaque tokens kept only as SHA-256 hashes (R-10; FR-020).

An access token lives 15 minutes, a refresh token 90 days from issue. The tokens of one
enrollment and of every refresh that follows share a family. Each refresh rotates the refresh
token: the old row records when (``used_at``), under which ``Idempotency-Key`` (``rotation_key``),
and its successor (``replaced_by_id``). The old token is accepted again only for the grace
re-issue: the same key, within 60 s, while the successor is unused. Any other repeat is reuse.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid
from dataclasses import dataclass
from enum import StrEnum

ACCESS_TTL = dt.timedelta(minutes=15)
REFRESH_TTL = dt.timedelta(days=90)
CHILD_VIEW_TTL = dt.timedelta(minutes=15)
GRACE_WINDOW = dt.timedelta(seconds=60)


class CredentialKind(StrEnum):
    ACCESS = "ACCESS"
    REFRESH = "REFRESH"
    CHILD_VIEW = "CHILD_VIEW"

    @property
    def lifetime(self) -> dt.timedelta:
        return {"ACCESS": ACCESS_TTL, "REFRESH": REFRESH_TTL, "CHILD_VIEW": CHILD_VIEW_TTL}[self]


@dataclass(frozen=True, slots=True)
class DeviceCredential:
    id: uuid.UUID
    device_id: uuid.UUID
    kind: CredentialKind
    token_hash: bytes = dataclasses.field(repr=False)
    family_id: uuid.UUID
    expires_at: dt.datetime
    used_at: dt.datetime | None = None
    rotation_key: str | None = None
    replaced_by_id: uuid.UUID | None = None
    revoked_at: dt.datetime | None = None
    issued_with_id: uuid.UUID | None = None
    """ACCESS only: the REFRESH credential issued in the same pair."""

    @classmethod
    def issue(
        cls,
        *,
        credential_id: uuid.UUID,
        device_id: uuid.UUID,
        kind: CredentialKind,
        token_hash: bytes,
        family_id: uuid.UUID,
        now: dt.datetime,
        issued_with_id: uuid.UUID | None = None,
    ) -> DeviceCredential:
        if issued_with_id is not None and kind is not CredentialKind.ACCESS:
            raise ValueError("only an access token is issued with a refresh token")
        return cls(
            id=credential_id,
            device_id=device_id,
            kind=kind,
            token_hash=token_hash,
            family_id=family_id,
            expires_at=now + kind.lifetime,
            issued_with_id=issued_with_id,
        )

    def is_expired(self, now: dt.datetime) -> bool:
        """``expires_at`` is the first invalid instant."""
        return now >= self.expires_at

    def is_current(self, now: dt.datetime) -> bool:
        return self.revoked_at is None and not self.is_expired(now)

    @property
    def is_used(self) -> bool:
        return self.used_at is not None

    def revoke(self, now: dt.datetime) -> DeviceCredential:
        return self if self.revoked_at is not None else dataclasses.replace(self, revoked_at=now)

    def rotate(
        self, now: dt.datetime, *, key: str | None, successor_id: uuid.UUID
    ) -> DeviceCredential:
        """The first use of a refresh token: remember when, under which key, and its successor."""
        if self.kind is not CredentialKind.REFRESH or self.is_used:
            raise ValueError("only an unused refresh token can be rotated")
        return dataclasses.replace(self, used_at=now, rotation_key=key, replaced_by_id=successor_id)

    def allows_grace_reissue(
        self, now: dt.datetime, *, key: str | None, successor: DeviceCredential | None
    ) -> bool:
        """A lost-response retry: same key, within 60 s of the rotation, successor unused."""
        return (
            self.used_at is not None
            and key is not None
            and self.rotation_key == key
            and now - self.used_at < GRACE_WINDOW
            and successor is not None
            and not successor.is_used
            and successor.revoked_at is None
        )

    def reissued(self, successor_id: uuid.UUID) -> DeviceCredential:
        """After a grace re-issue the fresh pair is the successor; the window is not extended."""
        if self.used_at is None:
            raise ValueError("only a rotated refresh token can be re-issued")
        return dataclasses.replace(self, replaced_by_id=successor_id)
