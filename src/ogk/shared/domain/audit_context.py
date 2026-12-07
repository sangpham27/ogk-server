"""Who performed a change and from where (Constitution XII 1.1.0; research R-14, R-39)."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from typing import Literal

ActorRole = Literal["PARENT", "ADMIN", "SYSTEM", "DEVICE"]
UserRole = Literal["PARENT", "ADMIN"]

# The automatic revocation after refresh-token reuse (US2.12): triggered by a device request,
# recorded as that device, never refused for lack of an address (R-39).
REFRESH_REUSE = "refresh-reuse"

_SYSTEM_KEY = object()


@dataclass(frozen=True, slots=True)
class AuditContext:
    """The actor of a change, with the trusted source IP of the request that triggered it.

    - ``PARENT`` / ``ADMIN``: the requesting user and the request's address.
    - ``DEVICE``: the requesting device (no user) and the request's address. Only the
      refresh-reuse revocation (origin ``refresh-reuse``) may lack the address.
    - ``SYSTEM``: a change no request triggered (a migration or a scheduled job), built only by
      ``AuditContext.system(origin, run_at)``. It has no user, device or address, and records its
      origin and run time instead.

    An address is never invented.
    """

    actor_user_id: uuid.UUID | None
    actor_role: ActorRole
    source_ip: str | None
    actor_device_id: uuid.UUID | None = None
    origin: str | None = None
    origin_run_at: dt.datetime | None = None
    _key: object = field(default=None, repr=False, compare=False)

    @classmethod
    def system(cls, origin: str, run_at: dt.datetime) -> AuditContext:
        """The only way to build a SYSTEM context: the migration or job, and when it ran."""
        if not origin or origin == REFRESH_REUSE:
            raise ValueError("a SYSTEM context needs the origin of its migration or job (R-39)")
        if run_at is None or run_at.utcoffset() is None:
            raise ValueError("a SYSTEM context needs the timezone-aware time its origin ran")
        return cls(
            actor_user_id=None,
            actor_role="SYSTEM",
            source_ip=None,
            origin=origin,
            origin_run_at=run_at,
            _key=_SYSTEM_KEY,
        )

    @classmethod
    def device(
        cls,
        device_id: uuid.UUID,
        source_ip: str | None,
        *,
        origin: str | None = None,
        run_at: dt.datetime | None = None,
    ) -> AuditContext:
        """A change a device's request triggered (enrollment, the refresh-reuse revocation)."""
        return cls(
            actor_user_id=None,
            actor_role="DEVICE",
            source_ip=source_ip,
            actor_device_id=device_id,
            origin=origin,
            origin_run_at=run_at,
        )

    def __post_init__(self) -> None:
        if (self.origin is None) != (self.origin_run_at is None):
            raise ValueError("an origin needs the time it ran, and a run time its origin")
        if self.origin_run_at is not None and self.origin_run_at.utcoffset() is None:
            raise ValueError("an origin's run time must be timezone-aware")
        if self.actor_role == "SYSTEM":
            if self._key is not _SYSTEM_KEY:
                raise ValueError("a SYSTEM context is built only by AuditContext.system()")
            return
        if self.origin is not None and not (
            self.actor_role == "DEVICE" and self.origin == REFRESH_REUSE
        ):
            raise ValueError("only SYSTEM and the refresh-reuse revocation carry an origin")
        if self.actor_role == "DEVICE":
            if self.actor_device_id is None:
                raise ValueError("a DEVICE audit actor requires a device id")
            if self.actor_user_id is not None:
                raise ValueError("a DEVICE audit actor names no user")
            if not self.source_ip and self.origin != REFRESH_REUSE:
                raise ValueError("a DEVICE audit actor requires the request's source IP")
            return
        if self.actor_device_id is not None:
            raise ValueError("a user audit actor names no device")
        if self.actor_user_id is None:
            raise ValueError("a non-SYSTEM audit actor requires a user id")
        if not self.source_ip:
            raise ValueError("a non-SYSTEM audit actor requires the request's source IP")
