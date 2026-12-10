"""Quickstart Q8, Q8a and Q8d as user journeys (task T128; US4.1 - US4.3, US4.5 - US4.9,
US4.12, US4.13, US4.15 - US4.17).

Each journey is red until the GREEN task named in its marker completes it. US4.4 (default
profile) is regression only: the US3 tests re-tagged by T130 prove it. Q8b and Q8c (dataset
release, delivery after the restart) need a database at 0005 and live in
test_q08b_q08c_dataset_release.py.

The simulated agent's evaluator (tests/agent_sim/enforcement.py, T341) decides from the signed
document and the agent's lock state alone: ``decide_host(document, host, state)`` and
``decide_application(document, state, exe_name=..., sha256=...)`` return a decision with
``allowed`` and the deciding ``kind`` from ``precedence`` (Contract Pack v1.4.0).
"""

from __future__ import annotations

import base64
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import API
from tests.acceptance.test_q05_q07_policies import (
    Agent,
    apply,
    child_policy,
    content,
    enroll_agent,
    error_code,
    fingerprint,
    policy_rows,
    publish,
)
from tests.api.devices.conftest import Household

pytestmark = pytest.mark.req(
    "FR-029",
    "FR-030",
    "FR-031",
    "FR-032",
    "FR-036",
    "FR-037",
    "FR-101",
    "FR-102",
    "FR-108",
    "FR-109",
    "FR-110",
)

CODES = ("EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE")
HASH = "0f" * 32
MIB = 1024 * 1024


def rule(domain: str, action: str = "BLOCK", *, subdomains: bool = False) -> dict[str, Any]:
    return {"action": action, "domain": domain, "include_subdomains": subdomains, "reason": "R"}


def app(value: str, action: str = "BLOCK", match_type: str = "EXE_NAME") -> dict[str, Any]:
    return {"action": action, "match_type": match_type, "value": value, "reason": "R"}


def child_view(client: TestClient, agent: Agent) -> dict[str, str]:
    token = client.post(f"{API}/device/child-view-tokens", headers=agent.headers())
    assert token.status_code == 201, token.text
    return {"Authorization": f"Bearer {token.json()['token']}"}


def issues(response: Any) -> list[tuple[str, str]]:
    return sorted((d["field"], d["issue"]) for d in response.json()["error"]["details"])


# ----------------------------------------------------------------------------- Q8
@pytest.mark.red(story="US4", task="T138")
@pytest.mark.req("FR-038", "SC-012")
def test_q8_rules_reach_the_device_and_exemptions_are_listed(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    agent = enroll_agent(bclient, home, fingerprint())
    apply(bclient, agent)

    # US4.1, US4.3 (regression): rules reach the signed document exactly as sent, with reasons.
    applications = [app("game.exe"), app(HASH, "ALLOW", "SHA256")]
    domains = [rule("videos.example", subdomains=True), rule("xn--bcher-kva.example", "ALLOW")]
    published = publish(bclient, home, 1, content(applications=applications, domains=domains))
    assert published.status_code == 201, published.text
    document = apply(bclient, agent)
    assert sorted(document["applications"], key=lambda r: r["value"]) == sorted(
        applications, key=lambda r: r["value"]
    )
    assert sorted(document["domains"], key=lambda r: r["domain"]) == sorted(
        domains, key=lambda r: r["domain"]
    )
    assert document["safesearch_enabled"] is True

    # US4.5 (regression): an exact block of an exempted resource is refused; a wider one kept.
    exact = publish(bclient, home, 2, content(domains=[rule("emergency.example")]))
    assert (exact.status_code, error_code(exact)) == (422, "EXEMPTION_CONFLICT")
    db.execute(
        "INSERT INTO exempted_resources (id, kind, value, include_subdomains, purpose, label)"
        " VALUES (?, 'DOMAIN', 'portal.school.example', 1, 'EDUCATION', 'School portal (test)')",
        (str(uuid.uuid4()),),
    )
    wider = publish(bclient, home, 2, content(domains=[rule("school.example", subdomains=True)]))
    assert wider.status_code == 201, wider.text
    assert [w["code"] for w in wider.json()["warnings"]] == ["EXEMPTION_PRESERVED"]
    exempted = {e["value"] for e in apply(bclient, agent)["exemptions"]}
    assert {"emergency.example", "portal.school.example"} <= exempted

    # US4.17: the parent and the child see the same exemption list, with label and purpose.
    parent_list = child_policy(bclient, home).json()["exemptions"]
    assert [(e["kind"], e["value"]) for e in parent_list] == sorted(
        (e["kind"], e["value"]) for e in parent_list
    )
    assert {"id", "kind", "value", "include_subdomains", "purpose", "label"} <= set(parent_list[0])
    labels = {e["value"]: (e["purpose"], e["label"]) for e in parent_list}
    assert labels["portal.school.example"] == ("EDUCATION", "School portal (test)")
    seen = bclient.get(f"{API}/child-view/policy", headers=child_view(bclient, agent))
    assert seen.status_code == 200, seen.text
    assert seen.json()["exemptions"] == parent_list


# ----------------------------------------------------------------------------- Q8a
@pytest.mark.red(story="US4", task="T136")
@pytest.mark.req("FR-026")
def test_q8a_invalid_values_are_refused_and_valid_ones_never_rewritten(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    before = policy_rows(db)
    bad = content(
        applications=[app("Game.exe"), app("a" * 63, match_type="SHA256")],
        domains=[
            rule("Example.com"),
            rule("example.com."),
            rule("https://example.com/x"),
            rule("1.2.3.44"),
            rule("news.example", "ALLOW"),
            rule("news.example"),
        ],
    )
    refused = publish(bclient, home, 1, bad)
    assert (refused.status_code, error_code(refused)) == (422, "VALIDATION_FAILED")
    assert issues(refused) == sorted(
        [
            ("content.applications[0].value", "INVALID_EXE_NAME"),
            ("content.applications[1].value", "INVALID_SHA256"),
            ("content.domains[0].domain", "INVALID_HOSTNAME"),
            ("content.domains[1].domain", "INVALID_HOSTNAME"),
            ("content.domains[2].domain", "INVALID_HOSTNAME"),
            ("content.domains[3].domain", "INVALID_HOSTNAME"),
            ("content.domains[5].domain", "DUPLICATE"),
        ]
    )
    assert policy_rows(db) == before

    # A valid internationalised name in punycode is stored and served exactly as sent.
    kept = publish(bclient, home, 1, content(domains=[rule("xn--bcher-kva.example")]))
    assert kept.status_code == 201, kept.text
    assert child_policy(bclient, home).json()["content"]["domains"] == [
        rule("xn--bcher-kva.example")
    ]


# ----------------------------------------------------------------------------- Q8d
@pytest.mark.red(story="US4", task="T139")
@pytest.mark.req("FR-038", "FR-105", "FR-106", "SC-021", "SC-023")
def test_q8d_precedence_time_limits_and_the_maximum_document(
    bclient: TestClient, home: Household
) -> None:
    from tests.agent_sim.enforcement import (  # noqa: PLC0415 - built by T341
        LockState,
        decide_application,
        decide_host,
    )

    agent = enroll_agent(bclient, home, fingerprint())
    blocked_games = content(categories={**content()["categories"], "GAMING": "BLOCK"})
    assert publish(bclient, home, 1, blocked_games).status_code == 201
    games = apply(bclient, agent)["categories"]["GAMING"]["domains"]
    assert len(games) >= 20  # US4.12: the dataset's GAMING list is in the document
    game, other_game = f"vn.{games[0]}", games[1]

    rules = content(
        categories=blocked_games["categories"],
        domains=[
            rule(game, "ALLOW"),
            rule("example.com", "ALLOW", subdomains=True),
            rule("ads.example.com"),
        ],
        applications=[app("homework.exe", "ALLOW"), app("game.exe")],
    )
    assert publish(bclient, home, 2, rules).status_code == 201
    document = apply(bclient, agent)
    assert document["precedence"] == [
        "EXEMPTION",
        "LOCK_COMMAND",
        "SCHEDULE_OR_QUOTA",
        "ALLOW_RULE",
        "BLOCK_RULE",
        "CATEGORY_BLOCK",
        "DEFAULT_ALLOW",
    ]

    def host(name: str, state: Any) -> tuple[bool, str]:
        decision = decide_host(document, name, state)
        return decision.allowed, decision.kind

    free = LockState()
    bedtime = LockState(schedule_restricted=True)
    used_up = LockState(quota_exhausted=True)
    locked = LockState(lock_command=True)
    # US4.15: while use is permitted, an allow rule beats a category and a block rule.
    assert host(game, free) == (True, "ALLOW_RULE")
    assert host("ads.example.com", free) == (True, "ALLOW_RULE")
    assert host(other_game, free) == (False, "CATEGORY_BLOCK")
    assert host("unlisted.example", free) == (True, "DEFAULT_ALLOW")
    # Time limits are absolute: bedtime, an exhausted quota and LOCK block even allowed hosts.
    assert host(game, bedtime) == (False, "SCHEDULE_OR_QUOTA")
    assert host(game, used_up) == (False, "SCHEDULE_OR_QUOTA")
    assert host(game, locked) == (False, "LOCK_COMMAND")
    # FR-038, SC-023: an exempted resource stays reachable in every state.
    for state in (free, bedtime, used_up, locked):
        assert host("emergency.example", state) == (True, "EXEMPTION")

    # US4.16: ALLOW and BLOCK application rules side by side; time limits apply to all.
    def run(name: str, state: Any) -> tuple[bool, str]:
        decision = decide_application(document, state, exe_name=name, sha256=None)
        return decision.allowed, decision.kind

    assert run("homework.exe", free) == (True, "ALLOW_RULE")
    assert run("game.exe", free) == (False, "BLOCK_RULE")
    assert run("notes.exe", free) == (True, "DEFAULT_ALLOW")
    assert run("homework.exe", bedtime) == (False, "SCHEDULE_OR_QUOTA")

    # US4.13: every category blocked and the maximum number of rules stays within 1 MiB.
    reason = "r" * 200
    biggest = content(
        categories=dict.fromkeys((*CODES, "UNCLASSIFIED"), "BLOCK"),
        applications=[
            {"action": "BLOCK", "match_type": "EXE_NAME", "value": f"app{i}.exe", "reason": reason}
            for i in range(500)
        ],
        domains=[
            {
                "action": "BLOCK",
                "domain": f"site{i}.example",
                "include_subdomains": True,
                "reason": reason,
            }
            for i in range(1000)
        ],
    )
    assert publish(bclient, home, 3, biggest).status_code == 201
    response = bclient.get(f"{API}/device/policy", headers=agent.headers())
    assert response.status_code == 200, response.text
    assert len(base64.b64decode(response.json()["document"])) <= MIB
    assert all(apply(bclient, agent)["categories"][code]["domains"] for code in CODES)
