"""A child's request and its decision (tasks T432; FR-063 - FR-065, FR-064a, FR-134; data-model.md
§3.8; research R-99 - R-101).

- ``ADDITIONAL_TIME`` carries no domain and no executable; ``BLOCKED_SITE`` carries the reported
  website's registrable domain (normalised by the application before it reaches here);
  ``BLOCKED_APP`` (Contract Pack v1.10.0) carries the reported program's executable name, checked
  by the application with the FR-101 application-name rule.
- **One expiry rule** (analysis H2, 2026-12-17): a request is live while ``created_at > now -
  30 d``. At exactly 30 days it is expired: reads show it ``EXPIRED`` with ``decided_at =
  created_at + 30 d`` before the ``SYSTEM`` job persists that, and a parent can no longer decide
  it. The SQL of the decision, the pending cap and the job uses the same boundary
  (``live_after``).
- A parent decides a live pending request once (``APPROVED`` or ``REJECTED``); ``EXPIRED`` is
  only ever set by expiry.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import uuid

from ogk.shared.domain.errors import Conflict, InvalidValue

EXPIRY = dt.timedelta(days=30)
PENDING_CAP = 3  # live pending requests of one type per device (TA-08, FR-133)


class RequestType(enum.StrEnum):
    ADDITIONAL_TIME = "ADDITIONAL_TIME"
    BLOCKED_SITE = "BLOCKED_SITE"
    BLOCKED_APP = "BLOCKED_APP"


class RequestStatus(enum.StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


PARENT_DECISIONS = (RequestStatus.APPROVED, RequestStatus.REJECTED)


class RequestAlreadyResolved(Conflict):
    def __init__(self) -> None:
        super().__init__(
            code="REQUEST_ALREADY_RESOLVED", message="The request is already resolved."
        )


class RequestExpired(Conflict):
    def __init__(self) -> None:
        super().__init__(code="REQUEST_EXPIRED", message="The request has expired.")


def live_after(now: dt.datetime) -> dt.datetime:
    """A pending request is live while its ``created_at`` is after this instant."""
    return now - EXPIRY


@dataclasses.dataclass(frozen=True, slots=True)
class ChildRequest:
    id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    device_id: uuid.UUID
    type: str
    domain: str | None
    status: str
    created_at: dt.datetime
    executable: str | None = None
    decided_by_user_id: uuid.UUID | None = None
    decided_at: dt.datetime | None = None
    decision_note: str | None = None

    @classmethod
    def new(
        cls,
        *,
        id: uuid.UUID,  # noqa: A002 - the contract's name
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        device_id: uuid.UUID,
        type: str,  # noqa: A002 - the contract's name
        domain: str | None,
        now: dt.datetime,
        executable: str | None = None,
    ) -> ChildRequest:
        kind = RequestType(type)
        if kind is RequestType.BLOCKED_SITE and domain is None:
            raise InvalidValue("domain", "REQUIRED")
        if kind is not RequestType.BLOCKED_SITE and domain is not None:
            raise InvalidValue("domain", "NOT_ALLOWED")
        if kind is RequestType.BLOCKED_APP and executable is None:
            raise InvalidValue("executable", "REQUIRED")
        if kind is not RequestType.BLOCKED_APP and executable is not None:
            raise InvalidValue("executable", "NOT_ALLOWED")
        return cls(
            id=id,
            parent_id=parent_id,
            child_id=child_id,
            device_id=device_id,
            type=kind.value,
            domain=domain,
            executable=executable,
            status=RequestStatus.PENDING.value,
            created_at=now,
        )

    def is_live(self, now: dt.datetime) -> bool:
        return self.status == RequestStatus.PENDING and self.created_at > live_after(now)

    def effective(self, now: dt.datetime) -> ChildRequest:
        """The request as reads must show it at ``now`` (an overdue pending one is expired)."""
        if self.status == RequestStatus.PENDING and not self.is_live(now):
            return dataclasses.replace(
                self, status=RequestStatus.EXPIRED.value, decided_at=self.created_at + EXPIRY
            )
        return self

    def decide(
        self, decision: str, by: uuid.UUID, note: str | None, now: dt.datetime
    ) -> ChildRequest:
        """The parent's decision; refused once resolved, expired or overdue."""
        status = RequestStatus(decision)
        if status not in PARENT_DECISIONS:
            raise ValueError(f"a parent cannot set {status.value}")
        shown = self.effective(now)
        if shown.status == RequestStatus.EXPIRED:
            raise RequestExpired
        if shown.status != RequestStatus.PENDING:
            raise RequestAlreadyResolved
        return dataclasses.replace(
            self,
            status=status.value,
            decided_at=now,
            decided_by_user_id=by,
            decision_note=note,
        )
