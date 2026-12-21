"""Public interface of the ``privacy`` module.

Other modules may import only this module (research R-05, R-33). ``replay_journal`` runs the
start-up journal replay (R-93) on a composed container; the lifespan calls it through
``bootstrap.run_startup_replay``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from ogk.modules.privacy.application.confirm import DeviceInstructions
from ogk.modules.privacy.application.replay import (
    JournalCoverageRefused,
    JournalStatus,
    ReplayReport,
)
from ogk.modules.privacy.domain.deletion import Confirmation, InstructionMessage
from ogk.modules.privacy.domain.journal import MalformedJournal
from ogk.modules.privacy.infrastructure.device_deactivation import CloseOpenInstructions
from ogk.modules.privacy.infrastructure.reference_checker import InstructionReferences
from ogk.modules.privacy.infrastructure.usage_tombstones import (
    TombstoneUsageFilter,
    deleted_ranges,
)
from ogk.platform.db.uow import UnitOfWork

__all__ = [
    "CloseOpenInstructions",
    "Confirmation",
    "DeviceInstructions",
    "InstructionMessage",
    "InstructionReferences",
    "JournalCoverageRefused",
    "JournalStatus",
    "MalformedJournal",
    "ReplayReport",
    "TombstoneUsageFilter",
    "deleted_ranges",
    "replay_journal",
    "tombstones_for_child",
]


def replay_journal(container: Any) -> ReplayReport:
    """Run the start-up journal replay on ``container`` (its ``business.privacy``)."""
    report: ReplayReport = container.business.privacy.replay.execute()
    return report


def tombstones_for_child(
    uow: UnitOfWork, child_id: uuid.UUID
) -> list[tuple[dt.datetime | None, dt.datetime]]:
    """The child's deletion tombstone ranges ``(start or None, end)`` in UTC (T455; FR-138), for
    the report's DELETED-day test. A tombstone exists as soon as a deletion request is accepted,
    so a day it covers is UNAVAILABLE whether or not the purge has finished (named alias of
    ``deleted_ranges`` for the reporting adapter)."""
    return deleted_ranges(uow, child_id)
