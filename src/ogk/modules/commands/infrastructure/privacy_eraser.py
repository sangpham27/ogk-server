"""The commands adapter for ``privacy.CommandsEraser`` (US8, T267; FR-079a; research R-92).

``delete_open``: inside the child deletion's transaction, the devices' open commands (``PENDING``,
``DELIVERED``, ``ACKNOWLEDGED``) are deleted: a device in deletion-only mode can no longer
acknowledge them, and nothing is delivered to it. ``delete_some``: the ``privacy_deletions`` job
deletes the remaining ones in chunks. Their ``COMMAND_ISSUED`` household records stay.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, select

from ogk.modules.commands.domain.values import OPEN_STATUSES
from ogk.modules.commands.infrastructure.models import RemoteCommandRow
from ogk.platform.db.uow import UnitOfWork


class CommandsPrivacyEraser:
    def delete_open(self, uow: UnitOfWork, device_ids: Sequence[uuid.UUID]) -> int:
        if not device_ids:
            return 0
        result = uow.session.execute(
            delete(RemoteCommandRow).where(
                RemoteCommandRow.device_id.in_(list(device_ids)),
                RemoteCommandRow.status.in_(sorted(OPEN_STATUSES)),
            )
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    def delete_some(self, uow: UnitOfWork, device_ids: Sequence[uuid.UUID], limit: int) -> int:
        if not device_ids:
            return 0
        ids = (
            select(RemoteCommandRow.id)
            .where(RemoteCommandRow.device_id.in_(list(device_ids)))
            .limit(limit)
        )
        result = uow.session.execute(delete(RemoteCommandRow).where(RemoteCommandRow.id.in_(ids)))
        return int(result.rowcount)  # type: ignore[attr-defined]
