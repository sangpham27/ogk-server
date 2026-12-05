"""Device credentials: opaque tokens kept only as SHA-256 hashes (R-10; FR-020).

An access token lives 15 minutes, a refresh token 90 days. The tokens of one enrollment and of
every refresh that follows share a family. Rotation, reuse detection, and the grace re-issue
arrive with ``RefreshDeviceTokens`` (T092).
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
    ) -> DeviceCredential:
        return cls(
            id=credential_id,
            device_id=device_id,
            kind=kind,
            token_hash=token_hash,
            family_id=family_id,
            expires_at=now + kind.lifetime,
        )

    def is_expired(self, now: dt.datetime) -> bool:
        """``expires_at`` is the first invalid instant."""
        return now >= self.expires_at

    def is_current(self, now: dt.datetime) -> bool:
        return self.revoked_at is None and not self.is_expired(now)

    def revoke(self, now: dt.datetime) -> DeviceCredential:
        return self if self.revoked_at is not None else dataclasses.replace(self, revoked_at=now)
