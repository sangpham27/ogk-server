"""Who performed a change and from where (Constitution XII; research R-14, finding C1)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

ActorRole = Literal["PARENT", "ADMIN", "SYSTEM"]


@dataclass(frozen=True, slots=True)
class AuditContext:
    """Built from the request context of the triggering request.

    ``SYSTEM`` is reserved for changes no request triggered; every other actor must carry the
    trusted source IP of its request. An IP is never invented.
    """

    actor_user_id: uuid.UUID | None
    actor_role: ActorRole
    source_ip: str | None

    def __post_init__(self) -> None:
        if self.actor_role != "SYSTEM":
            if self.actor_user_id is None:
                raise ValueError("a non-SYSTEM audit actor requires a user id")
            if not self.source_ip:
                raise ValueError("a non-SYSTEM audit actor requires the request's source IP")
