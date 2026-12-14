"""Public interface of the ``audit`` module (research R-05, R-33).

Other modules record audit data only through these transactional functions, passing their active
``UnitOfWork`` so the business change and its audit record are atomic (research R-06).
``PolicyHistory`` is the only read of ``policy_audit_records`` outside this module's own
verification: a child's history for the parent and for the child view, the same records and
content, source addresses included (T333, T174; Contract Pack v1.6.0).
"""

from __future__ import annotations

import uuid

from ogk.modules.audit.application.policy_history import (
    ChildOwnership,
    DeviceMembership,
)
from ogk.modules.audit.application.policy_history import PolicyHistory as _PolicyHistory
from ogk.modules.audit.application.recorder import AuditRecorderService
from ogk.modules.audit.application.security_retention import RetainSecurityEvents
from ogk.modules.audit.domain.records import CHANGED
from ogk.modules.audit.infrastructure.store import SqlAuditStore
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.ids import IdGenerator
from ogk.platform.security.cipher import FieldCipher

__all__ = [
    "CHANGED",
    "AuditRecorder",
    "PolicyHistory",
    "SecurityRetention",
    "verify_household_audit_chain",
    "verify_policy_audit_chain",
]


def _sql_store(uow: UnitOfWork, cipher: FieldCipher) -> SqlAuditStore:
    return SqlAuditStore(uow.session, cipher)


class AuditRecorder(AuditRecorderService):
    """Audit recorder bound to the SQL store."""

    def __init__(self, cipher: FieldCipher, clock: Clock, ids: IdGenerator) -> None:
        super().__init__(cipher, clock, ids, store_factory=_sql_store)


class PolicyHistory(_PolicyHistory):
    """The policy history (parent and child view) bound to the SQL store; the parent's
    ownership checks are ports bound in ``bootstrap`` (``audit`` imports no other module)."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        cipher: FieldCipher,
        *,
        child_belongs: ChildOwnership,
        device_belongs: DeviceMembership,
    ) -> None:
        super().__init__(
            uow,
            cipher,
            store_factory=_sql_store,
            child_belongs=child_belongs,
            device_belongs=device_belongs,
        )


class SecurityRetention(RetainSecurityEvents):
    """``retention_security`` bound to the SQL store (T175; research R-84)."""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock, cipher: FieldCipher) -> None:
        super().__init__(uow, clock, cipher, _sql_store)


def verify_policy_audit_chain(
    uow: UnitOfWork, recorder: AuditRecorder, parent_id: uuid.UUID
) -> bool:
    return recorder.verify_policy_chain(uow, parent_id)


def verify_household_audit_chain(
    uow: UnitOfWork, recorder: AuditRecorder, parent_id: uuid.UUID
) -> bool:
    return recorder.verify_household_chain(uow, parent_id)
