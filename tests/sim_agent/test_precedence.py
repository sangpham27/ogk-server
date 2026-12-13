"""Enforcement precedence in the simulated agent (tasks T132, T139; US4.15, US4.16; FR-038,
FR-108, FR-109, SC-012, SC-023; research R-53; Contract Pack v1.4.0, agent-sync-protocol §5).

The evaluator decides a host or an application from the document and the agent's lock state
alone, and reads the order from the document's ``precedence`` array:
``EXEMPTION`` > ``LOCK_COMMAND`` > ``SCHEDULE_OR_QUOTA`` > ``ALLOW_RULE`` > ``BLOCK_RULE`` >
``CATEGORY_BLOCK`` > ``DEFAULT_ALLOW``. Time limits are absolute: a ``LOCK`` command, a
restricted schedule slot and an exhausted quota block every host and application except the
exempted ones; allow and block rules apply only while use is permitted.

Documents here are unsigned test documents (the evaluator never sees a signature); T139's
agent-level tests go through the real enrollment, signed delivery and offline transport.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.agent_sim import enforcement as evaluator_module
from tests.agent_sim.client import Computer, SimulatedAgent
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, new_code
from tests.sim_agent.test_policy_sync import Network

pytestmark = [
    pytest.mark.sim_agent,
    pytest.mark.req("FR-038", "FR-108", "FR-109", "SC-012", "SC-023"),
]

ROOT = Path(__file__).resolve().parents[2]
PACK = json.loads(
    (ROOT / "docs/contract-pack/v1/vectors/policy-vectors.json").read_text(encoding="utf-8")
)
VECTORS = {v["name"]: v for v in PACK["vectors"]}
ORDER = [
    "EXEMPTION",
    "LOCK_COMMAND",
    "SCHEDULE_OR_QUOTA",
    "ALLOW_RULE",
    "BLOCK_RULE",
    "CATEGORY_BLOCK",
    "DEFAULT_ALLOW",
]


def enforcement() -> ModuleType:
    return evaluator_module


def state(**flags: bool) -> Any:
    lock_state: Any = enforcement().LockState(**flags)
    return lock_state


FREE, BEDTIME, USED_UP, LOCKED, GRACE = (
    {},
    {"schedule_restricted": True},
    {"quota_exhausted": True},
    {"lock_command": True},
    {"in_grace": True},
)
LOCKS = (BEDTIME, USED_UP, LOCKED)


def host(document: dict[str, Any], name: str, flags: dict[str, bool] | None = None) -> tuple:
    decision = enforcement().decide_host(document, name, state(**(flags or {})))
    return decision.allowed, decision.kind


def run(
    document: dict[str, Any],
    flags: dict[str, bool] | None = None,
    *,
    exe: str = "",
    sha256: str | None = None,
) -> tuple:
    decision = enforcement().decide_application(
        document, state(**(flags or {})), exe_name=exe, sha256=sha256
    )
    return decision.allowed, decision.kind


def rule(domain: str, action: str = "BLOCK", *, subdomains: bool = False) -> dict[str, Any]:
    return {"action": action, "domain": domain, "include_subdomains": subdomains, "reason": "R"}


def app(value: str, action: str = "BLOCK", match_type: str = "EXE_NAME") -> dict[str, Any]:
    return {"action": action, "match_type": match_type, "value": value, "reason": "R"}


def document(**changes: Any) -> dict[str, Any]:
    """A test document: the populated-categories vector's document with changes."""
    base = copy.deepcopy(VECTORS["policy-populated-categories"]["document"])
    return {**base, **changes}


def categories(**actions: str) -> dict[str, Any]:
    found = copy.deepcopy(VECTORS["policy-populated-categories"]["document"]["categories"])
    for code, action in actions.items():
        found[code]["action"] = action
    return found


# ----------------------------------------------------------------------------- the vector
def test_the_populated_categories_vector_decides_as_its_note_says() -> None:
    """ "ALLOW_RULE beats CATEGORY_BLOCK and BLOCK_RULE; every category domain covers its
    subdomains; UNCLASSIFIED blocked"."""
    doc = VECTORS["policy-populated-categories"]["document"]
    assert doc["precedence"] == ORDER
    assert host(doc, "vn.example-game.example") == (True, "ALLOW_RULE")
    assert host(doc, "example-game.example") == (False, "CATEGORY_BLOCK")
    assert host(doc, "eu.example-game.example") == (False, "CATEGORY_BLOCK")
    assert host(doc, "www.play.example") == (False, "CATEGORY_BLOCK")
    assert host(doc, "example.com") == (True, "ALLOW_RULE")
    assert host(doc, "ads.example.com") == (True, "ALLOW_RULE")
    assert host(doc, "learn.example") == (True, "DEFAULT_ALLOW")
    assert host(doc, "unlisted.example") == (False, "CATEGORY_BLOCK")  # UNCLASSIFIED blocked
    assert host(doc, "emergency.example") == (True, "EXEMPTION")
    assert host(doc, "sos.emergency.example") == (True, "EXEMPTION")


# ----------------------------------------------------------------------------- US4.15
def test_an_allow_rule_beats_a_blocked_category_and_a_narrower_block_rule() -> None:
    doc = document(
        categories=categories(UNCLASSIFIED="ALLOW"),
        domains=[
            rule("vn.example-game.example", "ALLOW"),
            rule("example.com", "ALLOW", subdomains=True),
            rule("ads.example.com"),
        ],
    )
    assert host(doc, "vn.example-game.example") == (True, "ALLOW_RULE")
    assert host(doc, "ads.example.com") == (True, "ALLOW_RULE")
    assert host(doc, "other.example") == (True, "DEFAULT_ALLOW")
    assert host(doc, "play.example") == (False, "CATEGORY_BLOCK")


def test_a_block_rule_matches_its_subdomains_only_when_asked() -> None:
    doc = document(
        categories=categories(UNCLASSIFIED="ALLOW"),
        domains=[rule("videos.example"), rule("tube.example", subdomains=True)],
    )
    assert host(doc, "videos.example") == (False, "BLOCK_RULE")
    assert host(doc, "m.videos.example") == (True, "DEFAULT_ALLOW")
    assert host(doc, "m.tube.example") == (False, "BLOCK_RULE")
    assert host(doc, "nottube.example") == (True, "DEFAULT_ALLOW")  # a label, not a suffix


@pytest.mark.parametrize(
    ("flags", "kind"),
    [(BEDTIME, "SCHEDULE_OR_QUOTA"), (USED_UP, "SCHEDULE_OR_QUOTA"), (LOCKED, "LOCK_COMMAND")],
)
@pytest.mark.req("FR-116")  # reused by US6 (T369)
def test_time_limits_are_absolute_for_hosts(flags: dict[str, bool], kind: str) -> None:
    doc = document(domains=[rule("vn.example-game.example", "ALLOW")])
    assert host(doc, "vn.example-game.example", flags) == (False, kind)
    assert host(doc, "learn.example", flags) == (False, kind)
    assert host(doc, "emergency.example", flags) == (True, "EXEMPTION")


@pytest.mark.req("FR-116")  # reused by US6 (T369)
def test_lock_command_ranks_above_the_schedule() -> None:
    doc = document()
    both = {**BEDTIME, **USED_UP, **LOCKED}
    assert host(doc, "learn.example", both) == (False, "LOCK_COMMAND")


def test_the_grace_period_alone_restricts_nothing() -> None:
    doc = document(domains=[rule("vn.example-game.example", "ALLOW")])
    assert host(doc, "vn.example-game.example", GRACE) == (True, "ALLOW_RULE")
    assert host(doc, "emergency.example", GRACE) == (True, "EXEMPTION")


# ----------------------------------------------------------------------------- US4.16
def test_allow_and_block_application_rules_side_by_side() -> None:
    sha = "0f" * 32
    doc = document(
        applications=[
            app("homework.exe", "ALLOW"),
            app("game.exe"),
            app(sha, "BLOCK", "SHA256"),
        ]
    )
    assert run(doc, exe="homework.exe") == (True, "ALLOW_RULE")
    assert run(doc, exe="game.exe") == (False, "BLOCK_RULE")
    assert run(doc, exe="renamed.exe", sha256=sha) == (False, "BLOCK_RULE")
    assert run(doc, exe="notes.exe") == (True, "DEFAULT_ALLOW")  # no allowlist-only mode
    for flags in LOCKS:
        assert run(doc, flags, exe="homework.exe")[0] is False
        assert run(doc, flags, exe="notes.exe")[0] is False


def test_an_exempted_application_runs_under_every_lock() -> None:
    doc = document(
        exemptions=[
            {
                "kind": "EXE_NAME",
                "value": "screenreader.exe",
                "include_subdomains": False,
                "purpose": "ACCESSIBILITY",
            }
        ],
        applications=[app("screenreader.exe")],
    )
    for flags in (FREE, *LOCKS):
        assert run(doc, flags, exe="screenreader.exe") == (True, "EXEMPTION")


def test_categories_never_decide_an_application() -> None:
    doc = document(categories=categories(UNCLASSIFIED="BLOCK", GAMING="BLOCK"))
    assert run(doc, exe="play.exe") == (True, "DEFAULT_ALLOW")


# ----------------------------------------------------------------------------- UNCLASSIFIED
def test_unclassified_blocked_blocks_a_host_in_no_list() -> None:
    doc = document(domains=[rule("homework.example", "ALLOW")])
    assert doc["categories"]["UNCLASSIFIED"]["action"] == "BLOCK"
    assert host(doc, "random.example") == (False, "CATEGORY_BLOCK")
    assert host(doc, "homework.example") == (True, "ALLOW_RULE")
    assert host(doc, "emergency.example") == (True, "EXEMPTION")
    assert host(doc, "learn.example") == (True, "DEFAULT_ALLOW")  # listed, allowed category


def test_an_allow_rule_still_wins_after_a_dataset_update() -> None:
    """A new dataset version adds the domain to a blocked category: the parent's rule wins."""
    before = document(
        categories=categories(UNCLASSIFIED="ALLOW"),
        domains=[rule("newgame.example", "ALLOW")],
    )
    assert host(before, "newgame.example") == (True, "ALLOW_RULE")
    after = copy.deepcopy(before)
    after["classification_revision"] += 1
    after["categories"]["GAMING"]["domains"] = sorted(
        [*after["categories"]["GAMING"]["domains"], "newgame.example"]
    )
    assert host(after, "newgame.example") == (True, "ALLOW_RULE")
    assert host(after, "play.newgame.example") == (False, "CATEGORY_BLOCK")


# ----------------------------------------------------------------------------- the order
def test_the_evaluator_reads_the_order_from_the_document() -> None:
    doc = document()
    assert host(doc, "ads.example.com") == (True, "ALLOW_RULE")
    swapped = [*ORDER]
    i, j = swapped.index("ALLOW_RULE"), swapped.index("BLOCK_RULE")
    swapped[i], swapped[j] = swapped[j], swapped[i]
    assert host(document(precedence=swapped), "ads.example.com") == (False, "BLOCK_RULE")
    category_first = [k for k in ORDER if k != "CATEGORY_BLOCK"]
    category_first.insert(1, "CATEGORY_BLOCK")
    permuted = document(precedence=category_first)
    assert host(permuted, "vn.example-game.example") == (False, "CATEGORY_BLOCK")


def test_an_unknown_precedence_kind_is_refused() -> None:
    with pytest.raises(ValueError, match="precedence"):
        host(document(precedence=[*ORDER, "SOMETHING_NEW"]), "learn.example")


# ----------------------------------------------------------------------------- T139: the agent
@pytest.fixture
def network(bclient: TestClient) -> Network:
    return Network(bclient)


@pytest.fixture
def agent(
    home: Household,
    *,
    bclient: TestClient,
    network: Network,
    tmp_path: Path,
    fake_clock: FakeClock,
) -> SimulatedAgent:
    simulated = SimulatedAgent(
        network,
        StateStore(tmp_path / "agent.json"),
        Computer("fp-precedence-0001"),
        today=lambda: fake_clock.now().date(),
    )
    simulated.enroll(new_code(bclient, home))
    assert simulated.sync_policy() == "applied"
    return simulated


def baseline_domains() -> list[str]:
    data = json.loads(
        (ROOT / "docs/contract-pack/v1/exemption-baseline.json").read_text(encoding="utf-8")
    )
    return [r["value"] for r in data["resources"] if r["kind"] == "DOMAIN"]


@pytest.mark.parametrize("flags", [FREE, BEDTIME, USED_UP, LOCKED, GRACE])
def test_the_agent_keeps_exemptions_reachable_offline_and_with_expired_credentials(
    agent: SimulatedAgent, network: Network, db: sqlite3.Connection, flags: dict[str, bool]
) -> None:
    del db
    network.online = False
    agent.state.access_token = "expired-or-refresh-failed"
    assert agent.sync_policy() == "offline"
    for name in baseline_domains():
        decision = agent.decide_host(name, state(**flags))
        assert (decision.allowed, decision.kind) == (True, "EXEMPTION"), name
    if flags in LOCKS:
        assert agent.decide_host("learn.example", state(**flags)).allowed is False


def test_without_a_valid_document_the_installer_baseline_applies(
    agent: SimulatedAgent,
) -> None:
    agent.state.policy_cache = None  # a corrupted or missing cache (§5 rule 6)
    for flags in (FREE, *LOCKS):
        for name in baseline_domains():
            decision = agent.decide_host(name, state(**flags))
            assert (decision.allowed, decision.kind) == (True, "EXEMPTION")
    assert agent.decide_host("anything.example", state(**LOCKED)).allowed is False
