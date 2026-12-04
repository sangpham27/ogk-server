"""``cleanup_auth``: delete sessions 24 h after they expired or were revoked (R-07; tasks T076).

Runs in chunks with a cancellation check between them, so shutdown stops it at a safe point.
Device credentials and enrollment codes join this job with US2 (T095).
"""

from __future__ import annotations

import datetime as dt

from ogk.modules.identity.application.context import IdentityContext
from ogk.platform.jobs import CancelToken

JOB_NAME = "cleanup_auth"
INTERVAL_SECONDS = 60 * 60
GRACE = dt.timedelta(hours=24)
CHUNK = 500


class CleanupAuth:
    def __init__(self, ctx: IdentityContext) -> None:
        self._ctx = ctx

    def run(self, token: CancelToken) -> int:
        cutoff = self._ctx.clock.now() - GRACE
        deleted = 0
        while not token.cancelled:
            removed = self._ctx.uow.run(
                lambda uow: self._ctx.sessions(uow).delete_finished_before(cutoff, CHUNK)
            )
            deleted += removed
            if removed < CHUNK:
                break
        return deleted
