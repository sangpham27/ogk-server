"""``ChildRequestGrants``: the 15-minute grant of an approved child request, written inside the
approval's own transaction (task T436; FR-065; research R-100).

The US6 issue step (``issue_in_transaction``) with origin ``CHILD_REQUEST`` and the request's
id. No idempotency key and no per-device limit: the request decides once (its conditional
transition), the contract declares no 429 on approval, and the pending cap bounds approvals.
A device that is not ACTIVE raises ``Conflict``; the caller maps it and rolls back.
"""

from __future__ import annotations

import uuid

from ogk.modules.commands.application.context import CommandsContext
from ogk.modules.commands.application.issue import issue_in_transaction
from ogk.modules.commands.domain.command import Command
from ogk.modules.commands.domain.values import GRANT_EXTRA_TIME
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.value_objects import ParentScope


class ChildRequestGrants:
    def __init__(self, ctx: CommandsContext) -> None:
        self.ctx = ctx

    def issue_in(
        self,
        uow: UnitOfWork,
        scope: ParentScope,
        audit: AuditContext,
        device_id: uuid.UUID,
        child_request_id: uuid.UUID,
    ) -> Command:
        return issue_in_transaction(
            self.ctx,
            uow,
            scope,
            audit,
            device_id=device_id,
            kind=GRANT_EXTRA_TIME,
            child_request_id=child_request_id,
        )
