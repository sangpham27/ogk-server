"""The largest policy document fits in 1 MiB (task T340; US4.13; FR-106, SC-021; R-52).

The worst case: every category blocked, 500 application rules and 1000 domain rules (the
limits) with 200-character reasons, the full exemption baseline, and every category listing
the shipped dataset. It runs in the ordinary suite, so every gate checks the limit; the compile
time is measured by the perf suite (tests/perf/test_policy_compile_time.py).
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from ogk.modules.policies.domain.content import MAX_APP_RULES, MAX_DOMAIN_RULES, REASON_MAX
from ogk.modules.policies.domain.effective import (
    EffectivePolicyCompiler,
    EffectivePolicyInputs,
    PolicySource,
)
from ogk.modules.policies.domain.exemptions import ExemptedResource, ExemptionSet
from ogk.modules.policies.domain.validator import PolicyValidator

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-106", "SC-021")]

ROOT = Path(__file__).resolve().parents[3]
MIB = 1024 * 1024
CATEGORIES = (
    "EDUCATION",
    "ENTERTAINMENT",
    "SOCIAL_NETWORKING",
    "GAMING",
    "AGE_INAPPROPRIATE",
    "UNCLASSIFIED",
)


def shipped_dataset() -> dict[str, tuple[str, ...]]:
    data = json.loads((ROOT / "data/classification/v1/domains.json").read_text(encoding="utf-8"))
    found: dict[str, list[str]] = {}
    for entry in data["entries"]:
        found.setdefault(entry["category"], []).append(entry["domain"])
    return {code: tuple(domains) for code, domains in found.items()}


def baseline() -> ExemptionSet:
    pack = ROOT / "docs/contract-pack/v1/exemption-baseline.json"
    data = json.loads(pack.read_text(encoding="utf-8"))
    return ExemptionSet(
        revision=int(data["revision"]),
        items=tuple(
            ExemptedResource(
                e["kind"], e["value"], e["include_subdomains"], e["purpose"], e["label"]
            )
            for e in data["resources"]
        ),
    )


def reason(i: int) -> str:
    return f"{i:05d} " + "r" * (REASON_MAX - 6)


def maximum_content() -> dict[str, Any]:
    """The largest content the validator accepts: every category blocked, every rule list full."""
    return {
        "weekday_quota_min": 1440,
        "weekend_quota_min": 1440,
        "schedule_slots": "1" * 336,
        "safesearch_enabled": True,
        "categories": dict.fromkeys(CATEGORIES, "BLOCK"),
        "applications": [
            {
                "action": "BLOCK",
                "match_type": "EXE_NAME",
                "value": f"application-{i:04d}.exe",
                "reason": reason(i),
            }
            for i in range(MAX_APP_RULES)
        ],
        "domains": [
            {
                "action": "BLOCK",
                "domain": f"blocked-site-number-{i:04d}.example.com",
                "include_subdomains": True,
                "reason": reason(i),
            }
            for i in range(MAX_DOMAIN_RULES)
        ],
    }


def maximum_inputs() -> EffectivePolicyInputs:
    raw = maximum_content()
    exemptions = baseline()
    content = PolicyValidator().validate(raw, exemptions).content
    return EffectivePolicyInputs(
        device_id=uuid.uuid4(),
        child_id=uuid.uuid4(),
        effective_revision=2**31 - 1,
        source=PolicySource(uuid.uuid4(), "DEVICE", 2**31 - 1),
        classification_revision=1,
        exemptions=exemptions,
        issued_at=dt.datetime(2026, 12, 10, 8, 0, tzinfo=dt.UTC),
        time_zone="America/Argentina/ComodRivadavia",
        content=content,
        category_domains=shipped_dataset(),
    )


def test_the_maximum_document_is_at_most_1_mib() -> None:
    inputs = maximum_inputs()
    assert len(inputs.content.applications) == MAX_APP_RULES
    assert len(inputs.content.domains) == MAX_DOMAIN_RULES
    data = EffectivePolicyCompiler().canonical(inputs)
    document = json.loads(data)
    assert all(c["action"] == "BLOCK" for c in document["categories"].values())
    assert sum(len(c["domains"]) for c in document["categories"].values()) >= 200
    assert len(data) <= MIB, f"{len(data)} bytes"
