"""Exempted resources are never blocked (task T132; FR-038, FR-108, SC-012, SC-023; R-53).

Across random allow and block rules (hosts and applications), random category actions, and
every combination of schedule lock, quota lock and ``LOCK`` command:

- every exempted resource (the baseline's domains and their subdomains, an exempted executable)
  is allowed, by ``EXEMPTION``;
- while any lock applies, every non-exempted host and application is blocked, whatever the
  rules say (time limits are absolute, Contract Pack v1.4.0).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.agent_sim import enforcement as evaluator_module

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-038", "FR-108", "SC-012", "SC-023")]

ROOT = Path(__file__).resolve().parents[2]
BASELINE = json.loads(
    (ROOT / "docs/contract-pack/v1/exemption-baseline.json").read_text(encoding="utf-8")
)
CODES = ("EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE")
ORDER = [
    "EXEMPTION",
    "LOCK_COMMAND",
    "SCHEDULE_OR_QUOTA",
    "ALLOW_RULE",
    "BLOCK_RULE",
    "CATEGORY_BLOCK",
    "DEFAULT_ALLOW",
]
EXEMPT_EXE = "screenreader.exe"
EXEMPTIONS = [
    {k: r[k] for k in ("kind", "value", "include_subdomains", "purpose")}
    for r in BASELINE["resources"]
] + [
    {
        "kind": "EXE_NAME",
        "value": EXEMPT_EXE,
        "include_subdomains": False,
        "purpose": "ACCESSIBILITY",
    }
]
EXEMPT_HOSTS = [r["value"] for r in BASELINE["resources"] if r["kind"] == "DOMAIN"]

labels = st.sampled_from(["a", "b", "game", "school", "ads", "news", "www", "m"])
tlds = st.sampled_from(["example", "example.com", "example.net"])
hosts = st.builds(
    lambda parts, tld: ".".join([*parts, tld]), st.lists(labels, min_size=1, max_size=3), tlds
)
actions = st.sampled_from(["ALLOW", "BLOCK"])
domain_rules = st.lists(
    st.builds(
        lambda h, a, s: {"action": a, "domain": h, "include_subdomains": s, "reason": "R"},
        st.one_of(hosts, st.sampled_from(EXEMPT_HOSTS)),
        actions,
        st.booleans(),
    ),
    max_size=8,
)
exe_names = st.sampled_from(["game.exe", "homework.exe", "notes.exe", EXEMPT_EXE])
app_rules = st.lists(
    st.builds(
        lambda v, a: {"action": a, "match_type": "EXE_NAME", "value": v, "reason": "R"},
        exe_names,
        actions,
    ),
    max_size=4,
)
category_lists = st.fixed_dictionaries(
    {code: st.lists(st.one_of(hosts, st.sampled_from(EXEMPT_HOSTS)), max_size=4) for code in CODES}
)


def enforcement() -> ModuleType:
    return evaluator_module


def document(
    rules: list[dict[str, Any]],
    apps: list[dict[str, Any]],
    lists: dict[str, list[str]],
    category_actions: list[str],
) -> dict[str, Any]:
    categories = {
        code: {"action": action, "domains": sorted(set(lists[code]))}
        for code, action in zip(CODES, category_actions, strict=False)
    }
    categories["UNCLASSIFIED"] = {"action": category_actions[-1], "domains": []}
    return {
        "domains": rules,
        "applications": apps,
        "categories": categories,
        "exemptions": EXEMPTIONS,
        "precedence": ORDER,
    }


@settings(max_examples=300, deadline=None)
@given(
    rules=domain_rules,
    apps=app_rules,
    lists=category_lists,
    category_actions=st.lists(actions, min_size=6, max_size=6),
    lock=st.fixed_dictionaries(
        {
            "schedule_restricted": st.booleans(),
            "quota_exhausted": st.booleans(),
            "lock_command": st.booleans(),
            "in_grace": st.booleans(),
        }
    ),
    probe=hosts,
    exe=exe_names,
)
def test_exempted_resources_are_never_blocked_and_locks_block_the_rest(
    *,
    rules: list[dict[str, Any]],
    apps: list[dict[str, Any]],
    lists: dict[str, list[str]],
    category_actions: list[str],
    lock: dict[str, bool],
    probe: str,
    exe: str,
) -> None:
    evaluator = enforcement()
    state = evaluator.LockState(**lock)
    doc = document(rules, apps, lists, category_actions)
    for name in EXEMPT_HOSTS:
        for candidate in (name, f"www.{name}"):
            decision = evaluator.decide_host(doc, candidate, state)
            assert (decision.allowed, decision.kind) == (True, "EXEMPTION"), candidate
    exempt_app = evaluator.decide_application(doc, state, exe_name=EXEMPT_EXE, sha256=None)
    assert (exempt_app.allowed, exempt_app.kind) == (True, "EXEMPTION")
    locked = lock["schedule_restricted"] or lock["quota_exhausted"] or lock["lock_command"]
    exempt_probe = any(probe == h or probe.endswith(f".{h}") for h in EXEMPT_HOSTS)
    if locked and not exempt_probe:
        assert evaluator.decide_host(doc, probe, state).allowed is False
    if locked and exe != EXEMPT_EXE:
        assert evaluator.decide_application(doc, state, exe_name=exe, sha256=None).allowed is False
