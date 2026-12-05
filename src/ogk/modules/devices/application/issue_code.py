"""``IssueEnrollmentCode``: a pairing code for one child, with the parent's consent (T091).

FR-016, FR-016a, FR-019, FR-022a; US2.1 - US2.4, US2.26. The code is issued only when the parent
acknowledges the consent text version set in the configuration; that request time is the consent
time. A parent holds at most 3 usable codes across all their children. The check, the new code,
and its audit record share one write transaction, so concurrent requests cannot exceed the limit
(``BEGIN IMMEDIATE`` serializes writers). The plaintext code leaves only in the result; the
database and the audit record never see it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.domain.pairing import MAX_ACTIVE_CODES, EnrollmentCode, PairingCode
from ogk.platform.db.types import to_db_ts
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import Conflict, InvalidValue, NotFound
from ogk.shared.domain.value_objects import ParentScope


class EnrollmentCodeLimitReached(Conflict):
    def __init__(self) -> None:
        super().__init__(
            code="ENROLLMENT_CODE_LIMIT_REACHED",
            message=(
                f"You already have {MAX_ACTIVE_CODES} unused pairing codes. Use one, or wait"
                " until one expires (10 minutes after it was requested)."
            ),
        )


@dataclass(frozen=True, slots=True)
class Issued:
    code: PairingCode
    record: EnrollmentCode


class IssueEnrollmentCode:
    def __init__(self, ctx: DevicesContext) -> None:
        self._ctx = ctx

    def execute(
        self,
        scope: ParentScope,
        audit: AuditContext,
        child_id: uuid.UUID,
        *,
        consent_text_version: str,
    ) -> Issued:
        ctx = self._ctx
        if consent_text_version != ctx.consent_text_version:
            raise InvalidValue("consent_text_version", "is not the current consent text version")

        def issue(uow: UnitOfWork) -> Issued:
            if not ctx.children.belongs_to(uow, scope, child_id):
                raise NotFound()
            codes = ctx.codes(uow)
            now = ctx.clock.now()
            if codes.count_usable(scope.parent_id, now) >= MAX_ACTIVE_CODES:
                raise EnrollmentCodeLimitReached()
            code = PairingCode.generate()
            record = EnrollmentCode.issue(
                code_id=ctx.ids.new_id(),
                parent_id=scope.parent_id,
                child_id=child_id,
                code_hash=ctx.code_hash(code.value),
                consent_text_version=consent_text_version,
                now=now,
            )
            codes.add(record)
            ctx.audit.record_household_change(
                uow,
                audit,
                parent_id=scope.parent_id,
                action="ENROLLMENT_CODE_ISSUED",
                target_type="ENROLLMENT_CODE",
                target_id=record.id,
                previous_value=None,
                new_value={
                    "child_id": str(child_id),
                    "consent_text_version": record.consent_text_version,
                    "expires_at": to_db_ts(record.expires_at),
                },
            )
            return Issued(code, record)

        return ctx.uow.run(issue)
