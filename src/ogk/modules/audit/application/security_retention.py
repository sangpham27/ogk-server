"""``retention_security``: security events older than a year are deleted (task T175; FR-125,
SC-031; research R-84; data-model.md ``security_events.occurred_at``; PRIVACY.md).

Every 24 h, through the ``JobRunner`` lease, at most 1 000 rows per transaction; the token is
checked before each chunk, so a stop waits for one short delete at most. A row is deleted when it
is older than 365 days by the app clock AND by SQLite's own clock, the window of the
``security_events_retention_only`` trigger, so a chunk never aborts on the trigger whatever the
app clock says.

A run is a SYSTEM change: one structured log entry (actor ``SYSTEM``, origin
``job:retention_security``, run time, deleted count), never an id, a type or an address, and no
audit record (R-67). Security events only: deleting administrator audit records after 365 days
(FR-078) is deferred to User Story 12, with the admin chain verifier (R-84). No job ever deletes
a policy audit record (R-85).
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.audit.domain.records import AuditStore
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.jobs import CancelToken
from ogk.platform.security.cipher import FieldCipher

JOB_NAME = "retention_security"
INTERVAL_SECONDS = 24 * 60 * 60
CHUNK = 1000
RETENTION = dt.timedelta(days=365)
ORIGIN = f"job:{JOB_NAME}"

log = logging.getLogger("ogk.audit.retention")

StoreFactory = Callable[[UnitOfWork, FieldCipher], AuditStore]


@dataclass(frozen=True)
class SecurityRetentionRun:
    run_at: dt.datetime
    deleted_security_events: int


class RetainSecurityEvents:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        clock: Clock,
        cipher: FieldCipher,
        store_factory: StoreFactory,
    ) -> None:
        self.uow = uow
        self.clock = clock
        self.cipher = cipher
        self.store_factory = store_factory

    def run(self, token: CancelToken) -> SecurityRetentionRun:
        run_at = self.clock.now()
        cutoff = run_at - RETENTION

        def chunk(uow: UnitOfWork) -> int:
            return self.store_factory(uow, self.cipher).delete_security_events_before(cutoff, CHUNK)

        deleted = 0
        while not token.cancelled:  # checked before each chunk
            removed = self.uow.run(chunk, write=True)
            deleted += removed
            if removed < CHUNK:
                break
        log.info(
            "retention run",
            extra={
                "job": JOB_NAME,
                "count": deleted,
                "details": {
                    "actor": "SYSTEM",
                    "origin": ORIGIN,
                    "run_at": run_at.isoformat(),
                    "deleted_security_events": deleted,
                },
            },
        )
        return SecurityRetentionRun(run_at, deleted)
