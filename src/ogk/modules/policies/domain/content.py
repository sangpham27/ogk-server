"""Policy content value objects (data-model.md §3.4; FR-023, FR-024, FR-026; PolicyContent).

The content is what a parent authors and every version stores: the screen-time quota and weekly
schedule, SafeSearch, an action for each of the six categories, and the application and domain
rules. US3 validates and signs all of it; the classification dataset belongs to US4.

The value objects refuse anything invalid (``ValueError``) as a last line of defence;
``PolicyValidator`` reports the same rules field by field.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

CATEGORY_CODES = (
    "EDUCATION",
    "ENTERTAINMENT",
    "SOCIAL_NETWORKING",
    "GAMING",
    "AGE_INAPPROPRIATE",
    "UNCLASSIFIED",
)
RULE_ACTIONS = ("ALLOW", "BLOCK")
MATCH_TYPES = ("EXE_NAME", "SHA256")

QUOTA_MAX_MIN = 1440
DAYS = 7
SLOTS_PER_DAY = 48  # half-hour slots, from 00:00 in the child's time zone
SCHEDULE_LENGTH = DAYS * SLOTS_PER_DAY  # 336, Monday first
MAX_APP_RULES = 500
MAX_DOMAIN_RULES = 1000
REASON_MAX = 200
EXE_NAME_MIN, EXE_NAME_MAX = 5, 128  # as the policy_app_rules CHECK
MAX_BMP_CODE_POINT = 0xFFFF

# The contract's Hostname: lowercase labels, at least two, a TLD of 2-63 characters.
HOSTNAME = re.compile(r"(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}")
SHA256_HEX = re.compile(r"[0-9a-f]{64}")


# ----------------------------------------------------------------------------- field checks
# Each returns the machine issue code (ErrorResponse details[].issue) or None when valid.
def quota_issue(value: Any) -> str | None:
    if not isinstance(value, int) or isinstance(value, bool):
        return "MUST_BE_INTEGER"
    return None if 0 <= value <= QUOTA_MAX_MIN else "OUT_OF_RANGE"


def schedule_issue(value: Any) -> str | None:
    if not isinstance(value, str):
        return "MUST_BE_STRING"
    if len(value) != SCHEDULE_LENGTH:
        return "LENGTH_MUST_BE_336"
    return None if set(value) <= {"0", "1"} else "ONLY_0_OR_1"


def action_issue(value: Any) -> str | None:
    return None if value in RULE_ACTIONS else "MUST_BE_ALLOW_OR_BLOCK"


def match_type_issue(value: Any) -> str | None:
    return None if value in MATCH_TYPES else "MUST_BE_EXE_NAME_OR_SHA256"


def app_value_issue(match_type: str, value: Any) -> str | None:
    if not isinstance(value, str):
        return "MUST_BE_STRING"
    if match_type == "SHA256":
        return None if SHA256_HEX.fullmatch(value) else "INVALID_SHA256"
    valid = (
        EXE_NAME_MIN <= len(value) <= EXE_NAME_MAX
        and value == value.lower()
        and value.endswith(".exe")
        and not any(c in value for c in "/\\:")
        and value.isprintable()
    )
    return None if valid else "INVALID_EXE_NAME"


def hostname_issue(value: Any) -> str | None:
    """The contract's Hostname, stricter on one point (FR-102, R-55, Contract Pack v1.3.10): a
    host whose last label is all digits is an IP literal (no top-level domain is all digits) and
    is refused, whatever the number of digits."""
    if not isinstance(value, str):
        return "MUST_BE_STRING"
    if not HOSTNAME.fullmatch(value) or value.rsplit(".", 1)[-1].isdigit():
        return "INVALID_HOSTNAME"
    return None


def boolean_issue(value: Any) -> str | None:
    return None if isinstance(value, bool) else "MUST_BE_BOOLEAN"


def reason_issue(value: Any) -> str | None:
    """A reason is shown to the child: 1-200 characters, stored NFC, BMP only (canonical JSON)."""
    if not isinstance(value, str):
        return "MUST_BE_STRING"
    text = unicodedata.normalize("NFC", value)
    if any(ord(c) > MAX_BMP_CODE_POINT for c in text):
        return "UNSUPPORTED_CHARACTER"
    return None if 1 <= len(text) <= REASON_MAX else "LENGTH_1_TO_200"


def _require(issue: str | None, what: str) -> None:
    if issue is not None:
        raise ValueError(f"invalid {what}: {issue}")


# ----------------------------------------------------------------------------- value objects
@dataclass(frozen=True, slots=True)
class ScreenTimeQuota:
    """Daily screen time in whole minutes, 0-1440, for weekdays and for weekends (FR-023)."""

    weekday_min: int
    weekend_min: int

    def __post_init__(self) -> None:
        _require(quota_issue(self.weekday_min), "weekday quota")
        _require(quota_issue(self.weekend_min), "weekend quota")


@dataclass(frozen=True, slots=True)
class WeeklySchedule:
    """7 x 48 half-hour slots, Monday first, ``1`` permitted and ``0`` restricted (FR-024)."""

    slots: str

    def __post_init__(self) -> None:
        _require(schedule_issue(self.slots), "schedule")

    @classmethod
    def daily(cls, day: str) -> WeeklySchedule:
        """The same 48-slot day for all seven days."""
        if len(day) != SLOTS_PER_DAY:
            raise ValueError("a day has 48 half-hour slots")
        return cls(day * DAYS)

    def permitted(self, day: int, slot: int) -> bool:
        """``day`` 0 = Monday; ``slot`` 0 = 00:00-00:30 in the child's time zone."""
        if not (0 <= day < DAYS and 0 <= slot < SLOTS_PER_DAY):
            raise ValueError("day 0-6 and slot 0-47")
        return self.slots[day * SLOTS_PER_DAY + slot] == "1"


@dataclass(frozen=True, slots=True)
class CategorySettings:
    """An action for each of the six categories, all present (FR-026)."""

    actions: Mapping[str, str]

    def __post_init__(self) -> None:
        if set(self.actions) != set(CATEGORY_CODES):
            raise ValueError("every one of the six categories needs an action")
        for code in CATEGORY_CODES:
            _require(action_issue(self.actions[code]), f"action for {code}")
        object.__setattr__(self, "actions", {c: self.actions[c] for c in CATEGORY_CODES})


@dataclass(frozen=True, slots=True)
class AppRule:
    action: str
    match_type: str
    value: str
    reason: str

    def __post_init__(self) -> None:
        _require(action_issue(self.action), "action")
        _require(match_type_issue(self.match_type), "match type")
        _require(app_value_issue(self.match_type, self.value), "application")
        _require(reason_issue(self.reason), "reason")
        object.__setattr__(self, "reason", unicodedata.normalize("NFC", self.reason))

    @property
    def sort_key(self) -> tuple[str, str, str]:
        return (self.action, self.match_type, self.value)  # R-17

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "match_type": self.match_type,
            "value": self.value,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class DomainRule:
    action: str
    domain: str
    include_subdomains: bool
    reason: str

    def __post_init__(self) -> None:
        _require(action_issue(self.action), "action")
        _require(hostname_issue(self.domain), "domain")
        _require(boolean_issue(self.include_subdomains), "include_subdomains")
        _require(reason_issue(self.reason), "reason")
        object.__setattr__(self, "reason", unicodedata.normalize("NFC", self.reason))

    @property
    def sort_key(self) -> tuple[str, str]:
        return (self.action, self.domain)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "domain": self.domain,
            "include_subdomains": self.include_subdomains,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class PolicyContent:
    """One version's full content. Rules are kept sorted by an explicit key (R-17)."""

    quota: ScreenTimeQuota
    schedule: WeeklySchedule
    safesearch_enabled: bool
    categories: CategorySettings
    applications: tuple[AppRule, ...] = field(default=())
    domains: tuple[DomainRule, ...] = field(default=())

    def __post_init__(self) -> None:
        _require(boolean_issue(self.safesearch_enabled), "safesearch_enabled")
        if len(self.applications) > MAX_APP_RULES:
            raise ValueError("at most 500 application rules")
        if len(self.domains) > MAX_DOMAIN_RULES:
            raise ValueError("at most 1000 domain rules")
        if len({(r.match_type, r.value) for r in self.applications}) != len(self.applications):
            raise ValueError("duplicate application rule")
        if len({r.domain for r in self.domains}) != len(self.domains):
            raise ValueError("duplicate domain rule")
        object.__setattr__(
            self, "applications", tuple(sorted(self.applications, key=lambda r: r.sort_key))
        )
        object.__setattr__(self, "domains", tuple(sorted(self.domains, key=lambda r: r.sort_key)))

    def to_dict(self) -> dict[str, Any]:
        """The contract's ``PolicyContent`` shape."""
        return {
            "weekday_quota_min": self.quota.weekday_min,
            "weekend_quota_min": self.quota.weekend_min,
            "schedule_slots": self.schedule.slots,
            "safesearch_enabled": self.safesearch_enabled,
            "categories": dict(self.categories.actions),
            "applications": [r.to_dict() for r in self.applications],
            "domains": [r.to_dict() for r in self.domains],
        }
