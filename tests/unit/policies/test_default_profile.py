"""The default profile (tasks T309; US3.1, FR-025, FR-034, FR-089; R-41).

Every new child, whatever the age band, starts from the 6-11 profile: weekday 120 and weekend
180 minutes; 22:00-06:00 restricted every day in the child's time zone; Age-inappropriate
blocked and the other categories allowed; SafeSearch on; no rules. Every delivered document
carries the warning thresholds 10, 5 and 1 minutes and a 60-second grace period. The frozen copy
the 0005 backfill uses is pinned to the same values in T310.
"""

from __future__ import annotations

import pytest

from ogk.modules.policies.domain.content import CATEGORY_CODES
from ogk.modules.policies.domain.default_profile import DEFAULT_PROFILE, default_profile
from ogk.modules.policies.domain.effective import GRACE_PERIOD_SEC, WARNING_THRESHOLDS_MIN

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-025", "FR-034", "FR-089")]

# 00:00-06:00 restricted (12 slots), 06:00-22:00 permitted (32), 22:00-24:00 restricted (4).
DAY = "000000000000111111111111111111111111111111110000"


def test_the_day_pattern_restricts_22_to_06() -> None:
    assert DAY == "0" * 12 + "1" * 32 + "0" * 4
    assert len(DAY) == 48


@pytest.mark.parametrize("age_band", ["UNDER_6", "AGE_6_11", "AGE_12_14", "AGE_15_17"])
@pytest.mark.req("FR-036")
def test_every_age_band_gets_the_decided_values(age_band: str) -> None:
    """US4.4 regression (delivered by US3): every new child starts from the default profile,
    AGE_INAPPROPRIATE blocked and SafeSearch on."""
    profile = default_profile(age_band)
    assert profile == DEFAULT_PROFILE
    assert profile.to_dict() == {
        "weekday_quota_min": 120,
        "weekend_quota_min": 180,
        "schedule_slots": DAY * 7,
        "safesearch_enabled": True,
        "categories": {
            "EDUCATION": "ALLOW",
            "ENTERTAINMENT": "ALLOW",
            "SOCIAL_NETWORKING": "ALLOW",
            "GAMING": "ALLOW",
            "AGE_INAPPROPRIATE": "BLOCK",
            "UNCLASSIFIED": "ALLOW",
        },
        "applications": [],
        "domains": [],
    }


def test_an_unknown_age_band_is_refused() -> None:
    with pytest.raises(ValueError, match="age band"):
        default_profile("ADULT")


def test_every_category_is_present() -> None:
    assert set(DEFAULT_PROFILE.categories.actions) == set(CATEGORY_CODES)


def test_thresholds_and_grace_period() -> None:
    assert WARNING_THRESHOLDS_MIN == (10, 5, 1)
    assert GRACE_PERIOD_SEC == 60


def test_the_slot_for_a_time_reads_the_schedule() -> None:
    schedule = DEFAULT_PROFILE.schedule
    for day in range(7):  # Monday = 0
        assert not schedule.permitted(day, 0)  # 00:00
        assert not schedule.permitted(day, 11)  # 05:30
        assert schedule.permitted(day, 12)  # 06:00
        assert schedule.permitted(day, 43)  # 21:30
        assert not schedule.permitted(day, 44)  # 22:00
        assert not schedule.permitted(day, 47)  # 23:30
