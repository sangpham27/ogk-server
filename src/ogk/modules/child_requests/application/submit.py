"""``SubmitRequest``: a child asks for more time, reports a blocked website, or reports a blocked
application (task T207; FR-063, FR-064, FR-133, FR-134; research R-99; analysis H4; Contract Pack
v1.10.0 ``BLOCKED_APP``).

1. The child view's token decides the child and the device; the route passes them.
2. A read answers an earlier submission with the same ``Idempotency-Key`` as a replay (the caller
   compares the hash), before the cap is checked.
3. A reported host is reduced to its registrable domain (422 ``domain`` ``INVALID_HOSTNAME``); a
   reported executable must already be a bare lower-case ``*.exe`` file name (422 ``executable``
   ``INVALID_EXE_NAME``, the FR-101 rule of application rules; the server never rewrites it).
4. One ``BEGIN IMMEDIATE`` transaction: the live pending count of the type on the device (409
   ``TOO_MANY_PENDING_REQUESTS`` at 3) and the insert. A unique-key conflict means a concurrent
   submission with the key committed first: it is re-read and answered as the replay.

No household audit record is written: the child is not a household actor (R-99).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from ogk.modules.child_requests.application.context import ChildRequestsContext
from ogk.modules.child_requests.application.repositories import IdempotencyKeyTaken
from ogk.modules.child_requests.domain.request import PENDING_CAP, ChildRequest, RequestType
from ogk.modules.policies.public import app_value_issue
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import Conflict, InvalidValue


@dataclass(frozen=True, slots=True)
class Requester:
    """Who the child view's token names (never taken from the body)."""

    parent_id: uuid.UUID
    child_id: uuid.UUID
    device_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class Submitted:
    request: ChildRequest
    replay_of: bytes | None = None
    """The stored request hash when this is a replay of an earlier submission, otherwise None."""


class TooManyPendingRequests(Conflict):
    def __init__(self) -> None:
        super().__init__(
            code="TOO_MANY_PENDING_REQUESTS",
            message="This device already has 3 pending requests of this type.",
        )


class SubmitRequest:
    def __init__(self, ctx: ChildRequestsContext) -> None:
        self.ctx = ctx

    def execute(
        self,
        requester: Requester,
        kind: str,
        host: str | None,
        *,
        idempotency_key: str | None,
        request_hash: bytes,
        executable: str | None = None,
    ) -> Submitted:
        ctx = self.ctx
        if idempotency_key is not None:
            replay = ctx.uow.run(
                lambda uow: self._replay(uow, requester.device_id, idempotency_key), write=False
            )
            if replay is not None:
                return replay
        domain = self._domain(kind, host)
        program = self._executable(kind, executable)

        def write(uow: UnitOfWork) -> ChildRequest:
            return self._write(uow, requester, kind, domain, idempotency_key, request_hash, program)

        try:
            return Submitted(ctx.uow.run(write))
        except IdempotencyKeyTaken:
            if idempotency_key is None:
                raise
            found = ctx.uow.run(
                lambda uow: self._replay(uow, requester.device_id, idempotency_key), write=False
            )
            if found is None:
                raise
            return found

    def _replay(self, uow: UnitOfWork, device_id: uuid.UUID, key: str) -> Submitted | None:
        found = self.ctx.requests(uow).by_idempotency_key(device_id, key)
        return None if found is None else Submitted(found[0], replay_of=found[1] or b"")

    def _domain(self, kind: str, host: str | None) -> str | None:
        if kind == RequestType.BLOCKED_SITE:
            if host is None:
                raise InvalidValue("domain", "REQUIRED")
            return self.ctx.registrable_domain(host)
        if host is not None:
            raise InvalidValue("domain", "NOT_ALLOWED")
        return None

    @staticmethod
    def _executable(kind: str, executable: str | None) -> str | None:
        if kind == RequestType.BLOCKED_APP:
            if executable is None:
                raise InvalidValue("executable", "REQUIRED")
            issue = app_value_issue("EXE_NAME", executable)
            if issue is not None:
                raise InvalidValue("executable", issue)
            return executable
        if executable is not None:
            raise InvalidValue("executable", "NOT_ALLOWED")
        return None

    def _write(  # noqa: PLR0917 - the submission's parts, passed on from execute
        self,
        uow: UnitOfWork,
        requester: Requester,
        kind: str,
        domain: str | None,
        key: str | None,
        request_hash: bytes,
        executable: str | None = None,
    ) -> ChildRequest:
        ctx = self.ctx
        now = ctx.clock.now()
        repository = ctx.requests(uow)
        if repository.live_pending_count(requester.device_id, kind, now) >= PENDING_CAP:
            raise TooManyPendingRequests
        request = ChildRequest.new(
            id=ctx.ids.new_id(),
            parent_id=requester.parent_id,
            child_id=requester.child_id,
            device_id=requester.device_id,
            type=kind,
            domain=domain,
            now=now,
            executable=executable,
        )
        repository.add(
            request,
            idempotency_key=key,
            request_hash=request_hash if key is not None else None,
        )
        return request
