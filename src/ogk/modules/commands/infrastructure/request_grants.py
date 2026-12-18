"""The grants of child requests, for the child-request reads (task T208; Contract Pack v1.8.0
``ChildRequest.grant_command``; research R-102).

A request's grant is the ``GRANT_EXTRA_TIME`` command whose ``child_request_id`` names it (at
most one, a partial unique index). Its status is the effective one at ``now``: an open command
past its ``expires_at`` reads as ``EXPIRED`` before the expiry job has run, as US6 reads show it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Collection

from sqlalchemy import select

from ogk.modules.commands.infrastructure.models import RemoteCommandRow
from ogk.modules.commands.infrastructure.repositories import to_command
from ogk.platform.db.uow import UnitOfWork


class RequestGrantStatuses:
    def statuses(
        self, uow: UnitOfWork, request_ids: Collection[uuid.UUID], now: dt.datetime
    ) -> dict[uuid.UUID, tuple[uuid.UUID, str]]:
        """``{request_id: (command_id, effective status)}`` for the requests that have a grant."""
        if not request_ids:
            return {}
        rows = uow.session.scalars(
            select(RemoteCommandRow).where(RemoteCommandRow.child_request_id.in_(request_ids))
        ).all()
        found = {}
        for row in rows:
            command = to_command(row).effective(now)
            assert row.child_request_id is not None
            found[row.child_request_id] = (command.id, command.status)
        return found
