"""``expire_child_requests``: a request pending 30 days or more is stored ``EXPIRED`` (task T211;
FR-064a; research R-101, P-2; analysis H2).

Hourly, through the ``JobRunner`` lease: ``status = 'EXPIRED'`` and ``decided_at = created_at +
30 d`` for every pending request with ``created_at <= now - 30 d`` (the complement of the
decision's condition, so a decision and the job never both win), in transactions of at most
1 000 rows, the cancel token checked between them. Reads already show such a request
``EXPIRED``, so the job only makes the stored status match.

A run is a SYSTEM change: when it changed rows it writes one structured log entry (actor
``SYSTEM``, origin ``job:expire_child_requests``, run time, count); no audit record (a request's
expiry is not a household change by anyone).
"""

from __future__ import annotations

import logging

from ogk.modules.child_requests.application.context import ChildRequestsContext
from ogk.modules.child_requests.domain.request import live_after
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken

JOB_NAME = "expire_child_requests"
INTERVAL_SECONDS = 3600
ORIGIN = f"job:{JOB_NAME}"
CHUNK = 1000

log = logging.getLogger("ogk.child_requests.expiry")


class ExpireRequests:
    def __init__(self, ctx: ChildRequestsContext) -> None:
        self._ctx = ctx

    def run(self, token: CancelToken) -> int:
        ctx = self._ctx
        run_at = ctx.clock.now()
        cutoff = live_after(run_at)
        total = 0
        while not token.cancelled:

            def expire(uow: UnitOfWork) -> int:
                return ctx.requests(uow).expire_overdue(cutoff, CHUNK)

            expired = ctx.uow.run(expire)
            total += expired
            if expired < CHUNK:
                break
        if total:
            log.info(
                "expiry run",
                extra={
                    "job": JOB_NAME,
                    "count": total,
                    "details": {
                        "actor": "SYSTEM",
                        "origin": ORIGIN,
                        "run_at": run_at.isoformat(),
                        "expired_child_requests": total,
                    },
                },
            )
        return total
