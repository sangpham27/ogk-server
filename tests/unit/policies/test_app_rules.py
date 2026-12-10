"""Application rules (task T131; US4.6, US4.7, US4.16; FR-101, FR-109).

Lock-in: the validator delivered by User Story 3 already gives these outcomes. Values arrive
normalised and are never rewritten (FR-101).
"""

from __future__ import annotations

from typing import Any

import pytest

from ogk.modules.policies.domain.validator import PolicyValidator
from tests.unit.policies.test_validator import NO_EXEMPTIONS, details, valid

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-029", "FR-030", "FR-101")]


def with_app(**rule: Any) -> dict[str, Any]:
    content = valid()
    content["applications"][0].update(rule)
    return content


@pytest.mark.parametrize(
    "value", ["Game.exe", "GAME.EXE", "c:\\games\\game.exe", "games/game.exe", "game", ""]
)
def test_an_executable_name_must_be_a_bare_lower_case_exe(value: str) -> None:
    """US4.6: an upper-case name, a path, no `.exe` or an empty name is `INVALID_EXE_NAME`."""
    assert details(with_app(value=value)) == [
        {"field": "content.applications[0].value", "issue": "INVALID_EXE_NAME"}
    ]


@pytest.mark.parametrize("value", ["A" * 64, "a" * 63, "a" * 65, "g" * 64, "0f" * 31 + "0F"])
def test_a_sha256_must_be_64_lower_case_hex_characters(value: str) -> None:
    """US4.7: upper case, a wrong length or a non-hex character is `INVALID_SHA256`."""
    assert details(with_app(match_type="SHA256", value=value)) == [
        {"field": "content.applications[0].value", "issue": "INVALID_SHA256"}
    ]


@pytest.mark.parametrize(
    ("match_type", "value"), [("EXE_NAME", "my-game_2.exe"), ("SHA256", "0f" * 32)]
)
def test_a_valid_identifier_is_kept_exactly_as_sent(match_type: str, value: str) -> None:
    """FR-101: the server validates and never rewrites an identifier."""
    content = with_app(match_type=match_type, value=value)
    outcome = PolicyValidator().validate(content, NO_EXEMPTIONS)
    assert outcome.content.to_dict()["applications"][0]["value"] == value


def test_the_same_identifier_twice_is_a_duplicate() -> None:
    """US4.9: a second rule for the same executable name is `DUPLICATE`, whatever its action."""
    content = valid()
    content["applications"].append(dict(content["applications"][0], action="ALLOW"))
    assert details(content) == [{"field": "content.applications[1].value", "issue": "DUPLICATE"}]


@pytest.mark.req("FR-109")
def test_allow_and_block_application_rules_coexist() -> None:
    """US4.16: ALLOW and BLOCK rules side by side; there is no allowlist-only mode."""
    content = valid()
    content["applications"] = [
        {"action": "ALLOW", "match_type": "EXE_NAME", "value": "homework.exe", "reason": "School"},
        {"action": "BLOCK", "match_type": "EXE_NAME", "value": "game.exe", "reason": "Games"},
        {"action": "ALLOW", "match_type": "SHA256", "value": "0f" * 32, "reason": "Reader"},
    ]
    stored = PolicyValidator().validate(content, NO_EXEMPTIONS).content.to_dict()
    assert sorted(r["action"] for r in stored["applications"]) == ["ALLOW", "ALLOW", "BLOCK"]
