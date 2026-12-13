"""The commands adapter for ``devices.GrantedTimeReader`` (T382; FR-117; spec US6.18; research
R-74).

The seconds of a device's ``EXECUTED`` ``GRANT_EXTRA_TIME`` commands created in ``[start,
end)``, the child's current local date in UTC: a grant belongs to the local date on which it
was created, since it expires at the next local midnight. Grants add up with no cap; any other
status adds nothing.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import func, select

from ogk.modules.commands.domain.values import EXECUTED, GRANT_EXTRA_TIME
from ogk.modules.commands.infrastructure.models import RemoteCommandRow
from ogk.platform.db.uow import UnitOfWork


class CommandGrantedTime:
    def granted_sec(
        self, uow: UnitOfWork, device_id: uuid.UUID, start: dt.datetime, end: dt.datetime
    ) -> int:
        minutes = uow.session.scalar(
            select(func.coalesce(func.sum(RemoteCommandRow.grant_minutes), 0)).where(
                RemoteCommandRow.device_id == device_id,
                RemoteCommandRow.type == GRANT_EXTRA_TIME,
                RemoteCommandRow.status == EXECUTED,
                RemoteCommandRow.created_at >= start,
                RemoteCommandRow.created_at < end,
            )
        )
        return int(minutes or 0) * 60
