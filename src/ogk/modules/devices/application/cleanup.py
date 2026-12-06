"""Device credentials and pairing codes in ``cleanup_auth`` (tasks T095, T289; R-10, FR-022).

- A credential, revoked or not, is deleted 24 h after it expired. Until it expires a revoked
  credential stays on the revocation list (403 DEVICE_REVOKED); this replaces T095's first rule
  of deleting revoked credentials 24 h after revocation.
- A pairing code is deleted 24 h after it expired or was used; the device keeps its own copy of
  the consent (``consent_*`` columns).

Runs in chunks with a cancellation check between them, like the session cleanup.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable

from ogk.modules.devices.application.context import DevicesContext
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken

GRACE = dt.timedelta(hours=24)
CHUNK = 500


class CleanupDeviceAuth:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def run(self, token: CancelToken) -> int:
        ctx = self._ctx
        cutoff = ctx.clock.now() - GRACE
        credentials = self._in_chunks(
            token, lambda uow: ctx.credentials(uow).delete_expired_before(cutoff, CHUNK)
        )
        codes = self._in_chunks(
            token, lambda uow: ctx.codes(uow).delete_finished_before(cutoff, CHUNK)
        )
        return credentials + codes

    def _in_chunks(self, token: CancelToken, delete_chunk: Callable[[UnitOfWork], int]) -> int:
        deleted = 0
        while not token.cancelled:
            removed = self._ctx.uow.run(delete_chunk)
            deleted += removed
            if removed < CHUNK:
                break
        return deleted
