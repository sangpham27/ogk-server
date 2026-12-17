"""The deletion journal's entries (FR-129; research R-93; data-model.md, the deletion journal).

The file itself is written by ``privacy.infrastructure.journal``; the use cases see it through
``privacy.application.ports.DeletionJournalPort``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass


class MalformedJournal(Exception):
    """A complete line that is not a valid entry; the message names the line, never its text."""


@dataclass(frozen=True, slots=True)
class NewJournalEntry:
    scope: str
    deletion_request_id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    range_start: dt.datetime | None
    range_end: dt.datetime | None
    end_local_date: dt.date
    created_at: dt.datetime


@dataclass(frozen=True, slots=True)
class JournalEntry:
    seq: int
    scope: str
    deletion_request_id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    range_start: dt.datetime | None
    range_end: dt.datetime | None
    end_local_date: dt.date
    created_at: dt.datetime


@dataclass(frozen=True, slots=True)
class JournalContents:
    entries: tuple[JournalEntry, ...]
    pruned_through: int
    last_seq: int
    torn: bool
