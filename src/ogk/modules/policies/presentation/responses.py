"""Policy response bodies, named like their contracts/openapi.yaml schemas (tasks T112, T333,
T138).

``PolicyView.exemptions`` lists the always-allowed resources with their contract ``id``,
``label`` and ``purpose``, sorted by ``(kind, value)``, in every parent view and the child view
(FR-110, R-54).
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import Field

from ogk.modules.policies.application.publish import Published
from ogk.modules.policies.application.queries import PolicyAtVersion
from ogk.modules.policies.domain.effective import GRACE_PERIOD_SEC, WARNING_THRESHOLDS_MIN
from ogk.platform.web.responses import ResponseBody, Timestamp
from ogk.platform.web.timestamps import api_timestamp

Action = Literal["ALLOW", "BLOCK"]


class PolicyCategories(ResponseBody):
    EDUCATION: Action
    ENTERTAINMENT: Action
    SOCIAL_NETWORKING: Action
    GAMING: Action
    AGE_INAPPROPRIATE: Action
    UNCLASSIFIED: Action


class AppRule(ResponseBody):
    action: Action
    match_type: Literal["EXE_NAME", "SHA256"]
    value: str
    reason: str


class DomainRule(ResponseBody):
    action: Action
    domain: str
    include_subdomains: bool
    reason: str


class PolicyContent(ResponseBody):
    weekday_quota_min: int
    weekend_quota_min: int
    schedule_slots: str
    safesearch_enabled: bool
    categories: PolicyCategories
    applications: list[AppRule]
    domains: list[DomainRule]


class ExemptedResource(ResponseBody):
    id: uuid.UUID
    kind: Literal["EXE_NAME", "SHA256", "DOMAIN"]
    value: str
    include_subdomains: bool
    purpose: Literal["EDUCATION", "EMERGENCY"]
    label: str


class PolicyView(ResponseBody):
    policy_id: uuid.UUID
    scope: Literal["CHILD", "DEVICE"]
    version: int
    content: PolicyContent
    warning_thresholds_min: list[int] = Field(default_factory=lambda: list(WARNING_THRESHOLDS_MIN))
    grace_period_sec: int = GRACE_PERIOD_SEC
    exemptions: list[ExemptedResource]
    created_at: Timestamp


class PolicyWarning(ResponseBody):
    code: Literal["EXEMPTION_PRESERVED"]
    field: str
    exemption_label: str


class AffectedDevice(ResponseBody):
    device_id: uuid.UUID
    effective_revision: int


class PolicyPublishResult(ResponseBody):
    policy: PolicyView
    warnings: list[PolicyWarning]
    affected_devices: list[AffectedDevice]


class PolicyVersionPage(ResponseBody):
    items: list[PolicyView]
    next_cursor: str | None


class DevicePolicyView(ResponseBody):
    device_id: uuid.UUID
    source: PolicyView
    has_override: bool
    effective_revision: int
    applied_effective_revision: int | None


def policy_view(found: PolicyAtVersion) -> PolicyView:
    return PolicyView.model_validate(
        {
            "policy_id": found.policy.id,
            "scope": found.policy.scope,
            "version": found.version.version,
            "content": found.version.content.to_dict(),
            "warning_thresholds_min": list(WARNING_THRESHOLDS_MIN),
            "grace_period_sec": GRACE_PERIOD_SEC,
            "exemptions": [
                {
                    "id": e.id,
                    "kind": e.kind,
                    "value": e.value,
                    "include_subdomains": e.include_subdomains,
                    "purpose": e.purpose,
                    "label": e.label,
                }
                for e in found.exemptions
            ],
            "created_at": api_timestamp(found.version.created_at),
        }
    )


def publish_result(published: Published) -> PolicyPublishResult:
    return PolicyPublishResult(
        policy=policy_view(
            PolicyAtVersion(published.policy, published.version, published.exemptions)
        ),
        warnings=[
            PolicyWarning(
                code="EXEMPTION_PRESERVED", field=w.field, exemption_label=w.exemption_label
            )
            for w in published.warnings
        ],
        affected_devices=[
            AffectedDevice(device_id=a.device_id, effective_revision=a.effective_revision)
            for a in published.affected
        ],
    )
