"""The default profile every new child starts from (FR-034, FR-089; R-41; tasks T309).

The 6-11 profile for every age band: weekday 120 and weekend 180 minutes; 22:00-06:00 restricted
every day in the child's time zone; Age-inappropriate blocked, the other categories allowed;
SafeSearch on; no rules. Migration 0005's backfill keeps a frozen copy of these values (T310).
"""

from __future__ import annotations

from ogk.modules.policies.domain.content import (
    CATEGORY_CODES,
    CategorySettings,
    PolicyContent,
    ScreenTimeQuota,
    WeeklySchedule,
)

AGE_BANDS = ("UNDER_6", "AGE_6_11", "AGE_12_14", "AGE_15_17")  # contract AgeBand

# 00:00-06:00 restricted (12 slots), 06:00-22:00 permitted (32), 22:00-24:00 restricted (4).
DEFAULT_DAY_SLOTS = "0" * 12 + "1" * 32 + "0" * 4

DEFAULT_PROFILE = PolicyContent(
    quota=ScreenTimeQuota(weekday_min=120, weekend_min=180),
    schedule=WeeklySchedule.daily(DEFAULT_DAY_SLOTS),
    safesearch_enabled=True,
    categories=CategorySettings(
        {code: "BLOCK" if code == "AGE_INAPPROPRIATE" else "ALLOW" for code in CATEGORY_CODES}
    ),
)


def default_profile(age_band: str) -> PolicyContent:
    """The same profile whatever the age band (FR-089); the parent then adjusts it."""
    if age_band not in AGE_BANDS:
        raise ValueError(f"unknown age band {age_band!r}")
    return DEFAULT_PROFILE
