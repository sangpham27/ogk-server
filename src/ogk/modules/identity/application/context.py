"""Collaborators shared by the identity use cases (wired in ``ogk.bootstrap``)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.audit.public import AuditRecorder
from ogk.modules.identity.domain.repositories import SessionRepository, UserRepository
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.ids import IdGenerator
from ogk.platform.security.passwords import PasswordHasher
from ogk.platform.security.tokens import TokenGenerator


@dataclass(frozen=True)
class IdentityContext:
    uow: UnitOfWorkFactory
    users: Callable[[UnitOfWork], UserRepository]
    sessions: Callable[[UnitOfWork], SessionRepository]
    hasher: PasswordHasher
    tokens: TokenGenerator
    clock: Clock
    ids: IdGenerator
    audit: AuditRecorder

    def security_event(
        self,
        uow: UnitOfWork,
        event_type: str,
        *,
        user_id: uuid.UUID | None,
        source_ip: str | None,
        reason_code: str | None = None,
    ) -> None:
        self.audit.record_security_event(
            uow,
            event_type=event_type,
            user_id=user_id,
            device_id=None,
            source_ip=source_ip,
            reason_code=reason_code,
        )
