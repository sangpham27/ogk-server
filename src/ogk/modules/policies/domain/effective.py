"""The effective policy of one device (research R-18, R-42; agent-sync-protocol §5).

- **Governing policy** (FR-042): the device override while it is active, else the child policy.
- **Effective revision** (FR-039, FR-097; R-18): every change of an input of the compiled
  document (a publish of the governing policy, an override set or removed, a dataset or exemption
  revision, the child's time zone) raises it by exactly one. The agent orders documents by it
  alone, so switching from override v7 back to child v3 is still a newer document.
- **Compilation**: ``EffectivePolicyCompiler`` is a pure function from its inputs to the
  document. Arrays are sorted by explicit keys (R-17): rules by ``(action, match_type, value)``
  and ``(action, domain)``, exemptions by ``(kind, value)``, category domains by name. The
  document carries the thresholds, the grace period, the exemption set and the precedence order,
  and no offline mode (FR-096).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ogk.modules.policies.domain.canonical import canonical_json
from ogk.modules.policies.domain.content import CATEGORY_CODES, PolicyContent
from ogk.modules.policies.domain.exemptions import ExemptionSet

POLICY_SCHEMA = "ogk.policy/1"
WARNING_THRESHOLDS_MIN = (10, 5, 1)  # FR-025
GRACE_PERIOD_SEC = 60  # FR-025
# Highest first (R-19; Contract Pack v1.4.0). Time limits are absolute: a LOCK command, bedtime and
# an exhausted quota lock everything but exemptions; allow and block rules apply only while use is
# permitted. LOCK_COMMAND is reserved before remote commands are built.
PRECEDENCE = (
    "EXEMPTION",
    "LOCK_COMMAND",
    "SCHEDULE_OR_QUOTA",
    "ALLOW_RULE",
    "BLOCK_RULE",
    "CATEGORY_BLOCK",
    "DEFAULT_ALLOW",
)
SCOPES = ("CHILD", "DEVICE")


@dataclass(frozen=True, slots=True)
class PolicySource:
    """The governing policy and version (the document's ``source``)."""

    policy_id: uuid.UUID
    scope: str
    version: int

    def __post_init__(self) -> None:
        if self.scope not in SCOPES:
            raise ValueError("a policy scope is CHILD or DEVICE")
        if self.version < 1:
            raise ValueError("a policy version starts at 1")


def governing_source(child: PolicySource, override: PolicySource | None) -> PolicySource:
    """The device override while it is active, otherwise the child policy (FR-042)."""
    if child.scope != "CHILD" or (override is not None and override.scope != "DEVICE"):
        raise ValueError("a child policy and a device override")
    return override if override is not None else child


@dataclass(frozen=True, slots=True)
class DevicePolicyRevision:
    """A device's effective revision and the source it was compiled from (R-18)."""

    effective_revision: int
    source: PolicySource

    def __post_init__(self) -> None:
        if self.effective_revision < 1:
            raise ValueError("an effective revision starts at 1")

    @classmethod
    def initial(cls, source: PolicySource) -> DevicePolicyRevision:
        return cls(1, source)

    def bump(self, source: PolicySource) -> DevicePolicyRevision:
        """After any change of an input: always exactly one more (R-46)."""
        return DevicePolicyRevision(self.effective_revision + 1, source)


@dataclass(frozen=True, slots=True)
class EffectivePolicyInputs:
    device_id: uuid.UUID
    child_id: uuid.UUID
    effective_revision: int
    source: PolicySource
    classification_revision: int
    exemptions: ExemptionSet
    issued_at: dt.datetime
    time_zone: str
    content: PolicyContent
    # Domains per classified category, from the classification snapshot at
    # ``classification_revision`` (R-52). UNCLASSIFIED never has any: absence means unclassified.
    category_domains: Mapping[str, Sequence[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.content, PolicyContent):
            raise TypeError("the content of a validated policy version")
        if self.effective_revision < 1:
            raise ValueError("an effective revision starts at 1")
        if self.issued_at.utcoffset() is None:
            raise ValueError("issued_at must be timezone-aware")
        if not self.time_zone:
            raise ValueError("the child's time zone")
        unknown = set(self.category_domains) - set(CATEGORY_CODES)
        if unknown:
            raise ValueError("domains for an unknown category")
        if self.category_domains.get("UNCLASSIFIED"):
            raise ValueError("UNCLASSIFIED lists no domain: absence means unclassified")


def _timestamp(instant: dt.datetime) -> str:
    """UTC with milliseconds, as every API timestamp: ``2026-11-29T08:15:00.000Z``."""
    utc = instant.astimezone(dt.UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


class EffectivePolicyCompiler:
    def compile(self, inputs: EffectivePolicyInputs) -> dict[str, Any]:
        content = inputs.content
        return {
            "schema": POLICY_SCHEMA,
            "device_id": str(inputs.device_id),
            "child_id": str(inputs.child_id),
            "effective_revision": inputs.effective_revision,
            "source": {
                "policy_id": str(inputs.source.policy_id),
                "scope": inputs.source.scope,
                "version": inputs.source.version,
            },
            "classification_revision": inputs.classification_revision,
            "exemption_revision": inputs.exemptions.revision,
            "issued_at": _timestamp(inputs.issued_at),
            "time_zone": inputs.time_zone,
            "screen_time": {
                "weekday_quota_min": content.quota.weekday_min,
                "weekend_quota_min": content.quota.weekend_min,
                "warning_thresholds_min": list(WARNING_THRESHOLDS_MIN),
                "grace_period_sec": GRACE_PERIOD_SEC,
                "schedule_slots": content.schedule.slots,
            },
            "applications": [r.to_dict() for r in content.applications],
            "domains": [r.to_dict() for r in content.domains],
            "categories": {
                code: {
                    "action": content.categories.actions[code],
                    "domains": sorted(inputs.category_domains.get(code, ())),
                }
                for code in CATEGORY_CODES
            },
            "safesearch_enabled": content.safesearch_enabled,
            "exemptions": [e.to_document() for e in inputs.exemptions.items],
            "precedence": list(PRECEDENCE),
        }

    def canonical(self, inputs: EffectivePolicyInputs) -> bytes:
        """The bytes that are signed and delivered (R-17)."""
        return canonical_json(self.compile(inputs))
