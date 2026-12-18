"""``IssueCommand``: a parent issues LOCK, UNLOCK or GRANT_EXTRA_TIME to one device (FR-056 -
FR-062, FR-115, FR-118, FR-121; research R-69, R-70, R-75, R-77).

1. A read decides, in this order: the device is the household's and not being deleted (else
   404, before anything else, so another household's device is never 429); an earlier command
   with the same ``Idempotency-Key`` is returned as a replay (the caller compares the hash);
   the device is ACTIVE (else 409 ``CONFLICT``).
2. The per-device limit (10 per 60 s) counts the issue; past it, 429 and nothing is created.
   Refused requests and replays never reach it.
3. One ``BEGIN IMMEDIATE`` transaction: the device's next sequence number (no row: a revoke
   committed in between wins, 409), the expiry (10 minutes, or a grant's next local midnight in
   the child's time zone), the insert, the supersession of every other open LOCK and UNLOCK by
   a new LOCK or UNLOCK (after the insert: ``superseded_by_id`` references it), and one
   ``COMMAND_ISSUED`` household record ``{command_id, type}``. Any failure rolls all of it back.
4. After commit, the notifier pushes ``command.cancelled`` for the superseded commands and
   ``command.deliver`` for the new one to a connected agent (best effort).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.commands.application.context import CommandsContext
from ogk.modules.commands.application.repositories import IdempotencyKeyTaken
from ogk.modules.commands.domain.command import Command, expires_at_for
from ogk.modules.commands.domain.values import (
    COMMAND_TYPES,
    GRANT_EXTRA_TIME,
    GRANT_MINUTES,
    LOCK_FAMILY,
    ORIGIN_CHILD_REQUEST,
    ORIGIN_PARENT,
    PENDING,
)
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.ratelimit import SlidingWindowRateLimiter
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import Conflict, InvalidValue, NotFound, RateLimited
from ogk.shared.domain.value_objects import ParentScope

ACTIVE = "ACTIVE"


@dataclass(frozen=True, slots=True)
class Issued:
    command: Command
    replay_of: bytes | None = None
    """The stored request hash when this is a replay of an earlier issue, otherwise None."""


class IssueCommand:
    def __init__(self, ctx: CommandsContext, limiter: SlidingWindowRateLimiter) -> None:
        self.ctx = ctx
        self._limiter = limiter

    def execute(
        self,
        scope: ParentScope,
        audit: AuditContext,
        device_id: uuid.UUID,
        kind: str,
        *,
        idempotency_key: str | None,
        request_hash: bytes,
    ) -> Issued:
        if kind not in COMMAND_TYPES:
            raise InvalidValue("type", "UNKNOWN_COMMAND_TYPE")
        ctx = self.ctx
        user_id = audit.actor_user_id
        replay = ctx.uow.run(
            lambda uow: self._check(uow, scope, device_id, user_id, idempotency_key), write=False
        )
        if replay is not None:
            return replay
        decision = self._limiter.hit(str(device_id))
        if not decision.allowed:
            raise RateLimited(decision.retry_after_seconds)
        try:
            return ctx.uow.run(
                self._write(
                    scope,
                    audit,
                    device_id=device_id,
                    kind=kind,
                    key=idempotency_key,
                    request_hash=request_hash,
                )
            )
        except IdempotencyKeyTaken:
            # The same key was used by a concurrent request that committed first.
            if idempotency_key is None or user_id is None:
                raise
            found = ctx.uow.run(
                lambda uow: ctx.commands(uow).by_idempotency_key(user_id, idempotency_key),
                write=False,
            )
            if found is None:
                raise
            return Issued(found[0], replay_of=found[1] or b"")

    def _check(
        self,
        uow: UnitOfWork,
        scope: ParentScope,
        device_id: uuid.UUID,
        user_id: uuid.UUID | None,
        key: str | None,
    ) -> Issued | None:
        entry = self.ctx.devices.device(uow, scope.parent_id, device_id)
        if entry is None:
            raise NotFound()
        if key is not None and user_id is not None:
            found = self.ctx.commands(uow).by_idempotency_key(user_id, key)
            if found is not None:
                return Issued(found[0], replay_of=found[1] or b"")
        if entry.status != ACTIVE:
            raise Conflict()
        return None

    def _write(
        self,
        scope: ParentScope,
        audit: AuditContext,
        *,
        device_id: uuid.UUID,
        kind: str,
        key: str | None,
        request_hash: bytes,
    ) -> Callable[[UnitOfWork], Issued]:
        ctx = self.ctx

        def write(uow: UnitOfWork) -> Issued:
            command = issue_in_transaction(
                ctx,
                uow,
                scope,
                audit,
                device_id=device_id,
                kind=kind,
                key=key,
                request_hash=request_hash if key is not None else None,
            )
            return Issued(command)

        return write


def issue_in_transaction(
    ctx: CommandsContext,
    uow: UnitOfWork,
    scope: ParentScope,
    audit: AuditContext,
    *,
    device_id: uuid.UUID,
    kind: str,
    key: str | None = None,
    request_hash: bytes | None = None,
    child_request_id: uuid.UUID | None = None,
) -> Command:
    """Step 3 of the issue, inside the caller's unit of work: the sequence (no row: the device is
    revoked, removed or being deleted, ``Conflict``), the expiry, the insert, the supersession
    of open LOCK and UNLOCK by a new one, the ``COMMAND_ISSUED`` record, and the agent told after
    the commit. A grant for a child request has origin ``CHILD_REQUEST`` and names it (US10,
    research R-100). The caller's rollback undoes all of it and tells no agent."""
    entry = ctx.devices.device(uow, scope.parent_id, device_id)
    seq = ctx.allocate_seq(uow, scope.parent_id, device_id)
    if entry is None or seq is None:
        raise Conflict()  # revoked or removed since the read: the revoke wins
    now = ctx.clock.now()
    zone = ctx.children.time_zone_of(uow, scope, entry.child_id)
    if zone is None:  # the child is gone: the device is no longer the household's
        raise NotFound()
    command = Command(
        id=ctx.ids.new_id(),
        parent_id=scope.parent_id,
        device_id=device_id,
        type=kind,
        grant_minutes=GRANT_MINUTES if kind == GRANT_EXTRA_TIME else None,
        seq=seq,
        status=PENDING,
        origin=ORIGIN_PARENT if child_request_id is None else ORIGIN_CHILD_REQUEST,
        created_at=now,
        expires_at=expires_at_for(kind, now, zone.zone),
        issued_by_user_id=audit.actor_user_id,
        child_request_id=child_request_id,
    )
    commands = ctx.commands(uow)
    commands.add(command, idempotency_key=key, request_hash=request_hash)
    # After the insert: superseded_by_id references the new command.
    superseded = (
        commands.supersede_open_lock_family(device_id, command.id, now)
        if kind in LOCK_FAMILY
        else []
    )
    ctx.audit.record_household_change(
        uow,
        audit,
        parent_id=scope.parent_id,
        action="COMMAND_ISSUED",
        target_type="DEVICE",
        target_id=device_id,
        previous_value=None,
        new_value={"command_id": str(command.id), "type": kind},
    )
    notifier = ctx.notifier
    if superseded:
        uow.on_commit(lambda: notifier.cancelled(device_id, superseded))
    uow.on_commit(lambda: notifier.deliver(command))
    return command
