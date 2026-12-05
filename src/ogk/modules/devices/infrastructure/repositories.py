"""SQL adapters for the devices repository ports."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ogk.modules.devices.domain.pairing import EnrollmentCode
from ogk.modules.devices.infrastructure.models import EnrollmentCodeRow


class SqlEnrollmentCodeRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, code: EnrollmentCode) -> None:
        self._session.add(
            EnrollmentCodeRow(
                id=code.id,
                code_hash=code.code_hash,
                parent_id=code.parent_id,
                child_id=code.child_id,
                consent_text_version=code.consent_text_version,
                consent_at=code.consent_at,
                created_at=code.created_at,
                expires_at=code.expires_at,
                consumed_at=code.consumed_at,
                consumed_device_id=code.consumed_device_id,
                revoked_at=code.revoked_at,
            )
        )
        self._session.flush()

    def count_usable(self, parent_id: uuid.UUID, now: dt.datetime) -> int:
        statement = select(func.count()).where(
            EnrollmentCodeRow.parent_id == parent_id,
            EnrollmentCodeRow.consumed_at.is_(None),
            EnrollmentCodeRow.revoked_at.is_(None),
            EnrollmentCodeRow.expires_at > now,
        )
        return int(self._session.execute(statement).scalar_one())
