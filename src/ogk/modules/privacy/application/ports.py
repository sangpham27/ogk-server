"""Ports of the ``privacy`` module (research R-33, R-89, R-91).

``InstructionNotifier`` is called after a deletion's transaction commits: the device gateway
binds it (T193) to post ``deletion.instruction`` to a connected agent. Until then nothing is
pushed; the agent still receives every open instruction in its heartbeat. ``DeletionKick`` asks
the ``privacy_deletions`` job to run soon (bound with the job, T412).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Protocol

from ogk.modules.privacy.domain.journal import JournalContents, JournalEntry, NewJournalEntry


class InstructionNotifier(Protocol):
    def post(self, device_ids: Sequence[uuid.UUID]) -> None:
        """Offer the devices' open instructions to their connected agents (best effort)."""
        ...


class NoInstructionNotifier:
    """Pushes nothing (until the gateway binds its notifier, T193)."""

    def post(self, device_ids: Sequence[uuid.UUID]) -> None:  # noqa: ARG002 - pushes nothing
        return None


class DeletionKick(Protocol):
    def __call__(self) -> None: ...


def no_kick() -> None:
    """The job runs on its own schedule (until it is registered, T412)."""
    return


class DeletionJournalPort(Protocol):
    """The deletion journal file (R-93), implemented by ``infrastructure.journal``."""

    def append(self, new: NewJournalEntry) -> JournalEntry: ...

    def read(self) -> JournalContents: ...

    def prune(self, cutoff: dt.datetime) -> int: ...
