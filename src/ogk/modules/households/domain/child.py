"""The child profile (FR-012, FR-013). Standard library only.

A child holds only what the service needs: a display name (nicknames welcome), an age band used
to choose default filtering, and the household time zone. Full names, birth dates, photos,
schools, and contact details have no place here.
"""

from __future__ import annotations

import datetime as dt
import enum
import uuid
from dataclasses import dataclass

from ogk.shared.domain.errors import InvalidValue
from ogk.shared.domain.value_objects import TimeZone

MAX_DISPLAY_NAME_LENGTH = 64


class AgeBand(enum.StrEnum):
    UNDER_6 = "UNDER_6"
    AGE_6_11 = "AGE_6_11"
    AGE_12_14 = "AGE_12_14"
    AGE_15_17 = "AGE_15_17"


def _display_name(text: str) -> str:
    name = text.strip() if isinstance(text, str) else ""
    if not name:
        raise InvalidValue("display_name", "DISPLAY_NAME_REQUIRED")
    if len(name) > MAX_DISPLAY_NAME_LENGTH:
        raise InvalidValue("display_name", "DISPLAY_NAME_TOO_LONG")
    return name


def _age_band(text: str) -> AgeBand:
    try:
        return AgeBand(text)
    except ValueError:
        raise InvalidValue("age_band", "UNKNOWN_AGE_BAND") from None


@dataclass(frozen=True, slots=True)
class ChildChanges:
    """A partial update; ``None`` leaves a field unchanged."""

    display_name: str | None = None
    age_band: str | None = None
    time_zone: str | None = None


@dataclass(slots=True)
class Child:
    id: uuid.UUID
    parent_id: uuid.UUID
    display_name: str
    age_band: AgeBand
    time_zone: TimeZone
    version: int
    created_at: dt.datetime
    updated_at: dt.datetime

    @classmethod
    def create(
        cls,
        *,
        child_id: uuid.UUID,
        parent_id: uuid.UUID,
        display_name: str,
        age_band: str,
        time_zone: str,
        now: dt.datetime,
    ) -> Child:
        return cls(
            id=child_id,
            parent_id=parent_id,
            display_name=_display_name(display_name),
            age_band=_age_band(age_band),
            time_zone=TimeZone(time_zone),
            version=1,
            created_at=now,
            updated_at=now,
        )

    def apply(self, changes: ChildChanges, now: dt.datetime) -> bool:
        """Apply ``changes``; returns True (and bumps the version) only if something changed."""
        name = (
            self.display_name
            if changes.display_name is None
            else _display_name(changes.display_name)
        )
        band = self.age_band if changes.age_band is None else _age_band(changes.age_band)
        zone = self.time_zone if changes.time_zone is None else TimeZone(changes.time_zone)
        if (name, band, zone) == (self.display_name, self.age_band, self.time_zone):
            return False
        self.display_name, self.age_band, self.time_zone = name, band, zone
        self.version += 1
        self.updated_at = now
        return True
