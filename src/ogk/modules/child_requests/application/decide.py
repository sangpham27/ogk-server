"""``DecideRequest``: a parent approves or rejects a child's request (task T437; FR-064a,
FR-065, FR-066, FR-073a, FR-134; research R-100; analysis H2, M1, M2).

1. The caller resolved the client address first (503 before anything is written).
2. A read: the request is the household's and its child is not deleted (else 404, NFR-004);
   the note follows the rule-reason rules (else 422 ``note``).
3. One ``BEGIN IMMEDIATE`` transaction:
   - the conditional transition ``WHERE status = 'PENDING' AND created_at > now - 30 d``; no row
     moved: a re-read answers 409 ``REQUEST_ALREADY_RESOLVED`` (decided) or ``REQUEST_EXPIRED``
     (expired or overdue: the expiry job, not a decision, expires it);
   - approving ``ADDITIONAL_TIME``: the grant through ``commands.public.ChildRequestGrants``
     in this transaction; a device that is not ACTIVE is 409 ``TARGET_DEVICE_INACTIVE`` and the
     whole transaction rolls back, so the request stays pending and can still be rejected;
   - approving ``BLOCKED_SITE`` or ``BLOCKED_APP`` records the decision only: no policy changes
     (FR-066; the parent adds an allow rule if they agree);
   - one ``CHILD_REQUEST_APPROVED`` / ``CHILD_REQUEST_REJECTED`` household record, target the
     child, ``{request_id, type, command_id}``: no note and no domain (the record outlives the
     request).
"""

from __future__ import annotations

import dataclasses
import uuid

from ogk.modules.child_requests.application.context import ChildRequestsContext
from ogk.modules.child_requests.application.reads import RequestView
from ogk.modules.child_requests.application.rules import decision_note
from ogk.modules.child_requests.domain.request import (
    ChildRequest,
    RequestAlreadyResolved,
    RequestExpired,
    RequestStatus,
    RequestType,
)
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import Conflict, NotFound
from ogk.shared.domain.value_objects import ParentScope

ACTIONS = {
    RequestStatus.APPROVED: "CHILD_REQUEST_APPROVED",
    RequestStatus.REJECTED: "CHILD_REQUEST_REJECTED",
}


class TargetDeviceInactive(Conflict):
    def __init__(self) -> None:
        super().__init__(
            code="TARGET_DEVICE_INACTIVE",
            message="The request's device is no longer active; the request can be rejected.",
        )


class DecideRequest:
    def __init__(self, ctx: ChildRequestsContext, decision: RequestStatus) -> None:
        self.ctx = ctx
        self.decision = decision

    def execute(
        self, scope: ParentScope, audit: AuditContext, request_id: uuid.UUID, note: str | None
    ) -> RequestView:
        ctx = self.ctx
        ctx.uow.run(lambda uow: self._owned(uow, scope, request_id), write=False)
        stored_note = decision_note(note)
        return ctx.uow.run(lambda uow: self._write(uow, scope, audit, request_id, stored_note))

    def _owned(self, uow: UnitOfWork, scope: ParentScope, request_id: uuid.UUID) -> ChildRequest:
        request = self.ctx.requests(uow).get(request_id)
        if (
            request is None
            or request.parent_id != scope.parent_id
            or not self.ctx.children.belongs_to(uow, scope, request.child_id)
        ):
            raise NotFound()
        return request

    def _write(
        self,
        uow: UnitOfWork,
        scope: ParentScope,
        audit: AuditContext,
        request_id: uuid.UUID,
        note: str | None,
    ) -> RequestView:
        ctx = self.ctx
        request = self._owned(uow, scope, request_id)  # deleted since the read: 404
        now = ctx.clock.now()
        assert audit.actor_user_id is not None
        moved = ctx.requests(uow).decide(
            request_id, status=self.decision.value, by=audit.actor_user_id, note=note, now=now
        )
        if not moved:
            # Under BEGIN IMMEDIATE the read above is current: a decided request is resolved;
            # an expired or overdue pending one is expired.
            decided_already = request.status in (RequestStatus.APPROVED, RequestStatus.REJECTED)
            raise RequestAlreadyResolved if decided_already else RequestExpired
        decided = dataclasses.replace(
            request,
            status=self.decision.value,
            decided_at=now,
            decided_by_user_id=audit.actor_user_id,
            decision_note=note,
        )
        grant = None
        if self.decision is RequestStatus.APPROVED and request.type == RequestType.ADDITIONAL_TIME:
            try:
                command = ctx.grant_issuer.issue_in(
                    uow, scope, audit, request.device_id, request.id
                )
            except Conflict:
                raise TargetDeviceInactive from None
            grant = (command.id, command.status)
        ctx.audit.record_household_change(
            uow,
            audit,
            parent_id=scope.parent_id,
            action=ACTIONS[self.decision],
            target_type="CHILD",
            target_id=request.child_id,
            previous_value=None,
            new_value={
                "request_id": str(request.id),
                "type": request.type,
                "command_id": None if grant is None else str(grant[0]),
            },
        )
        return RequestView(decided, grant)
