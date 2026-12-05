"""Repository ports for the devices module. Every method is scoped to a household (R-28)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Protocol

from ogk.modules.devices.domain.pairing import EnrollmentCode


class EnrollmentCodeRepository(Protocol):
    def add(self, code: EnrollmentCode) -> None: ...

    def count_usable(self, parent_id: uuid.UUID, now: dt.datetime) -> int:
        """The parent's codes that are unused, unrevoked, and unexpired at ``now`` (FR-016a)."""
        ...
