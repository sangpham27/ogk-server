"""``expire_commands``: overdue open commands are stored ``EXPIRED`` (tasks T378; FR-062,
FR-120; SC-029; research R-73).

Every 10 s, through the ``JobRunner`` lease, one transaction stores every open command with
``expires_at <= now`` as ``EXPIRED``, ``closed_origin = 'EXPIRY'``, ``completed_at =
expires_at`` (through the partial expiry index). Nothing is pushed: the agent checks
``expires_at`` itself (websocket §6.4 rule 2). Reads already show such a command ``EXPIRED``, so
the job keeps the stored status within SC-029's 15 s even when nobody reads it.

A run is a SYSTEM change: when it changed rows, it writes one structured log entry (actor
``SYSTEM``, origin ``job:expire_commands``, run time, count), never a device, command or address;
a run that changed nothing writes nothing (it runs every 10 s). No audit record: a command's
status changes are operational records of the command (R-75).
"""

from __future__ import annotations

import logging

from ogk.modules.commands.application.context import CommandsContext
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.jobs import CancelToken

JOB_NAME = "expire_commands"
INTERVAL_SECONDS = 10
ORIGIN = f"job:{JOB_NAME}"

log = logging.getLogger("ogk.commands.expiry")


class ExpireCommands:
    def __init__(self, ctx: CommandsContext) -> None:
        self._ctx = ctx

    def run(self, token: CancelToken) -> int:
        del token  # one short transaction: nothing to cancel between chunks
        run_at = self._ctx.clock.now()

        def expire(uow: UnitOfWork) -> int:
            return self._ctx.commands(uow).expire_due(run_at)

        expired = self._ctx.uow.run(expire)
        if expired:
            log.info(
                "expiry run",
                extra={
                    "job": JOB_NAME,
                    "count": expired,
                    "details": {
                        "actor": "SYSTEM",
                        "origin": ORIGIN,
                        "run_at": run_at.isoformat(),
                        "expired_commands": expired,
                    },
                },
            )
        return expired
