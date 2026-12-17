"""``retention_operational`` for commands: terminal commands older than 90 days are deleted
(tasks T167; FR-078; research R-78, R-67; PRIVACY.md).

Every 24 h, through the ``JobRunner`` lease, commands with ``completed_at < now - 90 d`` are
deleted, at most 1 000 rows per transaction, so heartbeats and issues wait at most one short
transaction. Open commands have no ``completed_at`` and are never deleted here (revoke and
removal close them, R-76; the device purge deletes the rest with the device, R-68).

A run is a SYSTEM change: it writes one structured log entry (actor ``SYSTEM``, origin
``job:retention_operational``, run time, deleted count), never a device, command or address, and
no audit record (R-67). Resolved child requests join the job through the
``OperationalRetentionStep`` port (US10, T209): those whose ``decided_at`` is more than 90 days ago
are deleted in chunks after the commands, counted under ``deleted_child_requests``.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.commands.application.context import CommandsContext
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken

JOB_NAME = "retention_operational"
INTERVAL_SECONDS = 24 * 60 * 60
CHUNK = 1000
RETENTION = dt.timedelta(days=90)
ORIGIN = f"job:{JOB_NAME}"

log = logging.getLogger("ogk.commands.retention")


@dataclass(frozen=True)
class RetentionRun:
    run_at: dt.datetime
    deleted_commands: int
    deleted_child_requests: int = 0


class RetainCommands:
    def __init__(self, ctx: CommandsContext) -> None:
        self.ctx = ctx

    def run(self, token: CancelToken) -> RetentionRun:
        run_at = self.ctx.clock.now()
        cutoff = run_at - RETENTION

        def chunk(uow: UnitOfWork) -> int:
            return self.ctx.commands(uow).delete_completed_before(cutoff, CHUNK)

        deleted = self._chunks(chunk, token)
        step = self.ctx.request_retention
        requests = 0
        if step is not None:
            requests = self._chunks(lambda uow: step.delete_some(uow, cutoff, CHUNK), token)
        log.info(
            "retention run",
            extra={
                "job": JOB_NAME,
                "count": deleted,
                "details": {
                    "actor": "SYSTEM",
                    "origin": ORIGIN,
                    "run_at": run_at.isoformat(),
                    "deleted_commands": deleted,
                    "deleted_child_requests": requests,
                },
            },
        )
        return RetentionRun(run_at, deleted, requests)

    def _chunks(self, chunk: Callable[[UnitOfWork], int], token: CancelToken) -> int:
        deleted = 0
        while not token.cancelled:  # checked between chunks
            removed = self.ctx.uow.run(chunk, write=True)
            deleted += removed
            if removed < CHUNK:
                break
        return deleted
