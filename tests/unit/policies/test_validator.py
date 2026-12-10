"""Policy validation (tasks T102; US3.3, US3.4, US3.7; FR-023 - FR-026, FR-038).

The whole content the contract defines is validated before anything is stored: quotas 0-1440,
a schedule of exactly 336 slots of ``0`` or ``1`` (Monday first), all six categories, rule
formats as in the contract schema, at most 500 application and 1000 domain rules, no field the
format does not define. Every failure gives one ``details[]`` entry per invalid field, with
``field`` (the path) and ``issue`` (a machine code); a submitted value is never echoed.

Exemptions (FR-038): a block rule that names an exempted resource exactly is refused with
``EXEMPTION_CONFLICT``; a wider rule that would also cover one is accepted with the warning
``EXEMPTION_PRESERVED``.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from ogk.modules.policies.domain.content import PolicyContent
from ogk.modules.policies.domain.exemptions import ExemptedResource, ExemptionSet
from ogk.modules.policies.domain.validator import ExemptionConflict, PolicyValidator
from ogk.shared.domain.errors import ValidationFailed

pytestmark = [
    pytest.mark.unit,
    pytest.mark.req("FR-023", "FR-024", "FR-026", "FR-038"),
]

NO_EXEMPTIONS = ExemptionSet(revision=0, items=())
EXEMPTIONS = ExemptionSet(
    revision=1,
    items=(
        ExemptedResource("DOMAIN", "school.kids.example", True, "EDUCATION", "School portal"),
        ExemptedResource("DOMAIN", "helpline.kids.example", False, "EMERGENCY", "Child helpline"),
        ExemptedResource("EXE_NAME", "helpline.exe", False, "EMERGENCY", "Helpline app"),
        ExemptedResource("SHA256", "a" * 64, False, "EDUCATION", "Learning app"),
    ),
)


def valid() -> dict[str, Any]:
    return {
        "weekday_quota_min": 120,
        "weekend_quota_min": 180,
        "schedule_slots": ("0" * 12 + "1" * 32 + "0" * 4) * 7,
        "safesearch_enabled": True,
        "categories": {
            "EDUCATION": "ALLOW",
            "ENTERTAINMENT": "ALLOW",
            "SOCIAL_NETWORKING": "ALLOW",
            "GAMING": "BLOCK",
            "AGE_INAPPROPRIATE": "BLOCK",
            "UNCLASSIFIED": "ALLOW",
        },
        "applications": [
            {"action": "BLOCK", "match_type": "EXE_NAME", "value": "game.exe", "reason": "Games"},
        ],
        "domains": [
            {
                "action": "BLOCK",
                "domain": "videos.example",
                "include_subdomains": True,
                "reason": "Videos",
            },
        ],
    }


def with_(path: str, value: Any) -> dict[str, Any]:
    """``valid()`` with one value replaced; ``path`` is dotted, list indexes as numbers."""
    content = valid()
    *parents, last = path.split(".")
    target: Any = content
    for part in parents:
        target = target[int(part)] if isinstance(target, list) else target[part]
    if isinstance(target, list):
        target[int(last)] = value
    else:
        target[last] = value
    return content


def details(content: Any, exemptions: ExemptionSet = NO_EXEMPTIONS) -> list[dict[str, Any]]:
    with pytest.raises(ValidationFailed) as refused:
        PolicyValidator().validate(content, exemptions)
    assert refused.value.code == "VALIDATION_FAILED"
    return refused.value.details


def test_a_valid_policy_is_accepted_as_content() -> None:
    outcome = PolicyValidator().validate(valid(), NO_EXEMPTIONS)
    assert isinstance(outcome.content, PolicyContent)
    assert outcome.warnings == ()
    assert outcome.content.to_dict() == valid()


# ----------------------------------------------------------------------------- screen time
@pytest.mark.parametrize("field", ["weekday_quota_min", "weekend_quota_min"])
@pytest.mark.parametrize(("value", "issue"), [(-1, "OUT_OF_RANGE"), (1441, "OUT_OF_RANGE")])
def test_quotas_are_0_to_1440(field: str, value: int, issue: str) -> None:
    assert details(with_(field, value)) == [{"field": f"content.{field}", "issue": issue}]


@pytest.mark.parametrize("value", [0, 1440])
def test_the_quota_bounds_are_accepted(value: int) -> None:
    PolicyValidator().validate(with_("weekday_quota_min", value), NO_EXEMPTIONS)


@pytest.mark.parametrize("value", [True, 60.0, "60", None])
def test_a_quota_is_a_whole_number(value: Any) -> None:
    assert details(with_("weekend_quota_min", value)) == [
        {"field": "content.weekend_quota_min", "issue": "MUST_BE_INTEGER"}
    ]


@pytest.mark.parametrize(
    ("slots", "issue"),
    [
        ("1" * 335, "LENGTH_MUST_BE_336"),
        ("1" * 337, "LENGTH_MUST_BE_336"),
        ("1" * 335 + "2", "ONLY_0_OR_1"),
        ("1" * 335 + " ", "ONLY_0_OR_1"),
        (["1"] * 336, "MUST_BE_STRING"),
    ],
)
def test_the_schedule_is_336_slots_of_0_or_1(slots: Any, issue: str) -> None:
    assert details(with_("schedule_slots", slots)) == [
        {"field": "content.schedule_slots", "issue": issue}
    ]


def test_safesearch_is_a_boolean() -> None:
    assert details(with_("safesearch_enabled", 1)) == [
        {"field": "content.safesearch_enabled", "issue": "MUST_BE_BOOLEAN"}
    ]


# ----------------------------------------------------------------------------- structure
def test_unknown_fields_are_refused_at_every_level() -> None:
    content = valid()
    content["offline_mode"] = "FAIL_OPEN"
    content["categories"]["SHOPPING"] = "BLOCK"
    content["applications"][0]["priority"] = 1
    content["domains"][0]["note"] = "x"
    assert details(content) == [
        {"field": "content.applications[0].priority", "issue": "UNKNOWN_FIELD"},
        {"field": "content.categories.SHOPPING", "issue": "UNKNOWN_FIELD"},
        {"field": "content.domains[0].note", "issue": "UNKNOWN_FIELD"},
        {"field": "content.offline_mode", "issue": "UNKNOWN_FIELD"},
    ]


def test_every_required_field_is_reported_missing() -> None:
    assert details({}) == [
        {"field": f"content.{name}", "issue": "REQUIRED"} for name in sorted(valid())
    ]


def test_all_six_categories_are_required_with_allow_or_block() -> None:
    content = valid()
    del content["categories"]["UNCLASSIFIED"]
    content["categories"]["GAMING"] = "LIMIT"
    assert details(content) == [
        {"field": "content.categories.GAMING", "issue": "MUST_BE_ALLOW_OR_BLOCK"},
        {"field": "content.categories.UNCLASSIFIED", "issue": "REQUIRED"},
    ]


@pytest.mark.parametrize("value", [[], "x", None])
def test_the_content_and_its_parts_have_their_types(value: Any) -> None:
    assert details(value) == [{"field": "content", "issue": "MUST_BE_OBJECT"}]
    assert details(with_("categories", value)) == [
        {"field": "content.categories", "issue": "MUST_BE_OBJECT"}
    ]


@pytest.mark.parametrize("value", [{}, "x", None])
def test_rule_lists_are_arrays_of_objects(value: Any) -> None:
    assert details(with_("applications", value)) == [
        {"field": "content.applications", "issue": "MUST_BE_ARRAY"}
    ]
    assert details(with_("domains.0", "x")) == [
        {"field": "content.domains[0]", "issue": "MUST_BE_OBJECT"}
    ]


# ----------------------------------------------------------------------------- limits
def app(index: int) -> dict[str, Any]:
    return {"action": "BLOCK", "match_type": "EXE_NAME", "value": f"a{index}.exe", "reason": "r"}


def site(index: int) -> dict[str, Any]:
    return {
        "action": "BLOCK",
        "domain": f"d{index}.example",
        "include_subdomains": False,
        "reason": "r",
    }


def test_500_application_and_1000_domain_rules_are_accepted() -> None:
    content = valid()
    content["applications"] = [app(i) for i in range(500)]
    content["domains"] = [site(i) for i in range(1000)]
    PolicyValidator().validate(content, NO_EXEMPTIONS)


def test_more_rules_are_refused() -> None:
    content = valid()
    content["applications"] = [app(i) for i in range(501)]
    content["domains"] = [site(i) for i in range(1001)]
    assert details(content) == [
        {"field": "content.applications", "issue": "TOO_MANY_ITEMS_MAX_500"},
        {"field": "content.domains", "issue": "TOO_MANY_ITEMS_MAX_1000"},
    ]


# ----------------------------------------------------------------------------- rule formats
@pytest.mark.parametrize(
    ("rule", "found"),
    [
        ({"action": "DENY"}, [("action", "MUST_BE_ALLOW_OR_BLOCK")]),
        ({"match_type": "PATH"}, [("match_type", "MUST_BE_EXE_NAME_OR_SHA256")]),
        ({"value": "Game.exe"}, [("value", "INVALID_EXE_NAME")]),
        ({"value": "game.com"}, [("value", "INVALID_EXE_NAME")]),
        ({"value": "c:\\games\\game.exe"}, [("value", "INVALID_EXE_NAME")]),
        ({"value": "x" * 125 + ".exe"}, [("value", "INVALID_EXE_NAME")]),
        ({"match_type": "SHA256", "value": "A" * 64}, [("value", "INVALID_SHA256")]),
        ({"match_type": "SHA256", "value": "a" * 63}, [("value", "INVALID_SHA256")]),
        ({"reason": ""}, [("reason", "LENGTH_1_TO_200")]),
        ({"reason": "r" * 201}, [("reason", "LENGTH_1_TO_200")]),
        ({"reason": "\U0001f3ae games"}, [("reason", "UNSUPPORTED_CHARACTER")]),
        ({"reason": "\ufa6c"}, [("reason", "UNSUPPORTED_CHARACTER")]),  # NFC gives U+242EE
        (
            {"action": "DENY", "reason": ""},
            [("action", "MUST_BE_ALLOW_OR_BLOCK"), ("reason", "LENGTH_1_TO_200")],
        ),
    ],
)
@pytest.mark.req("FR-029", "FR-030", "FR-031")
def test_application_rules_follow_the_contract_schema(
    rule: dict[str, Any], found: list[tuple[str, str]]
) -> None:
    """US4.2 regression (delivered by US3): a malformed SHA-256 or executable name, or a missing
    reason, is refused with the field and the issue."""
    content = valid()
    content["applications"][0].update(rule)
    assert details(content) == [
        {"field": f"content.applications[0].{field}", "issue": issue} for field, issue in found
    ]


@pytest.mark.req("FR-030")
def test_a_valid_sha256_rule_is_accepted() -> None:
    """US4.1 regression (delivered by US3): a SHA-256 application rule is accepted."""
    content = valid()
    content["applications"][0].update({"match_type": "SHA256", "value": "0f" * 32})
    PolicyValidator().validate(content, NO_EXEMPTIONS)


@pytest.mark.parametrize(
    ("rule", "found"),
    [
        ({"domain": "Videos.example"}, [("domain", "INVALID_HOSTNAME")]),
        ({"domain": "videos"}, [("domain", "INVALID_HOSTNAME")]),
        ({"domain": "*.videos.example"}, [("domain", "INVALID_HOSTNAME")]),
        ({"domain": "-videos.example"}, [("domain", "INVALID_HOSTNAME")]),
        ({"domain": "a" * 64 + ".example"}, [("domain", "INVALID_HOSTNAME")]),
        ({"include_subdomains": "yes"}, [("include_subdomains", "MUST_BE_BOOLEAN")]),
        ({"reason": None}, [("reason", "MUST_BE_STRING")]),
    ],
)
@pytest.mark.req("FR-032", "FR-037")
def test_domain_rules_follow_the_contract_schema(
    rule: dict[str, Any], found: list[tuple[str, str]]
) -> None:
    """US4.3 regression (delivered by US3): a domain rule states `include_subdomains` and carries a
    reason; malformed values are refused with the field and the issue."""
    content = valid()
    content["domains"][0].update(rule)
    assert details(content) == [
        {"field": f"content.domains[0].{field}", "issue": issue} for field, issue in found
    ]


def test_a_rule_missing_a_field_is_reported() -> None:
    content = valid()
    del content["domains"][0]["include_subdomains"]
    assert details(content) == [
        {"field": "content.domains[0].include_subdomains", "issue": "REQUIRED"}
    ]


def test_duplicate_rules_are_refused() -> None:
    content = valid()
    content["applications"].append(dict(content["applications"][0], action="ALLOW"))
    content["domains"].append(dict(content["domains"][0], reason="again"))
    assert details(content) == [
        {"field": "content.applications[1].value", "issue": "DUPLICATE"},
        {"field": "content.domains[1].domain", "issue": "DUPLICATE"},
    ]


def test_reasons_are_stored_nfc() -> None:
    content = valid()
    content["applications"][0]["reason"] = "Kho\u0302ng cho\u031bi game"  # decomposed
    outcome = PolicyValidator().validate(content, NO_EXEMPTIONS)
    assert outcome.content.applications[0].reason == "Không chơi game"


def test_rules_are_ordered_by_an_explicit_key() -> None:
    content = valid()
    content["applications"] = [app(2), dict(app(1), action="ALLOW"), app(0)]
    content["domains"] = [site(2), site(1)]
    outcome = PolicyValidator().validate(content, NO_EXEMPTIONS)
    assert [(r.action, r.value) for r in outcome.content.applications] == [
        ("ALLOW", "a1.exe"),
        ("BLOCK", "a0.exe"),
        ("BLOCK", "a2.exe"),
    ]
    assert [r.domain for r in outcome.content.domains] == ["d1.example", "d2.example"]


def test_values_are_never_echoed() -> None:
    content = with_("applications.0.value", "secret-name.bat")
    assert "secret-name" not in repr(details(content))


def test_the_input_is_not_modified() -> None:
    content = valid()
    before = copy.deepcopy(content)
    PolicyValidator().validate(content, NO_EXEMPTIONS)
    assert content == before


# ----------------------------------------------------------------------------- exemptions
@pytest.mark.parametrize(
    ("list_name", "rule", "field"),
    [
        ("domains", {"domain": "school.kids.example", "include_subdomains": False}, "domain"),
        ("domains", {"domain": "helpline.kids.example", "include_subdomains": True}, "domain"),
        ("domains", {"domain": "maths.school.kids.example"}, "domain"),  # inside the exemption
        ("applications", {"value": "helpline.exe"}, "value"),
        ("applications", {"match_type": "SHA256", "value": "a" * 64}, "value"),
    ],
)
def test_blocking_an_exempted_resource_exactly_is_a_conflict(
    list_name: str, rule: dict[str, Any], field: str
) -> None:
    """US4.5 regression (delivered by US3): an exact block of an exempted resource is
    `EXEMPTION_CONFLICT`."""
    content = valid()
    content[list_name][0].update(rule)
    with pytest.raises(ExemptionConflict) as refused:
        PolicyValidator().validate(content, EXEMPTIONS)
    assert refused.value.code == "EXEMPTION_CONFLICT"
    assert refused.value.details == [
        {"field": f"content.{list_name}[0].{field}", "issue": "EXEMPTION_CONFLICT"}
    ]


def test_allowing_an_exempted_resource_is_fine() -> None:
    content = valid()
    content["domains"][0].update({"action": "ALLOW", "domain": "school.kids.example"})
    assert PolicyValidator().validate(content, EXEMPTIONS).warnings == ()


def test_a_wider_rule_is_accepted_and_the_exemption_preserved() -> None:
    """US4.5 regression (delivered by US3): a wider rule is accepted with
    `EXEMPTION_PRESERVED`."""
    content = valid()  # domains[0] blocks videos.example, which covers nothing exempt
    content["domains"].append(
        {"action": "BLOCK", "domain": "kids.example", "include_subdomains": True, "reason": "All"}
    )
    outcome = PolicyValidator().validate(content, EXEMPTIONS)
    warnings = [(w.code, w.field, w.exemption_label) for w in outcome.warnings]
    assert warnings == [
        ("EXEMPTION_PRESERVED", "content.domains[1].domain", "Child helpline"),
        ("EXEMPTION_PRESERVED", "content.domains[1].domain", "School portal"),
    ]


def test_a_wider_rule_without_subdomains_covers_nothing_more() -> None:
    content = valid()
    content["domains"][0].update({"domain": "kids.example", "include_subdomains": False})
    assert PolicyValidator().validate(content, EXEMPTIONS).warnings == ()


def test_format_errors_are_reported_before_conflicts() -> None:
    content = valid()
    content["domains"][0]["domain"] = "school.kids.example"
    content["weekday_quota_min"] = 2000
    assert details(content, EXEMPTIONS) == [
        {"field": "content.weekday_quota_min", "issue": "OUT_OF_RANGE"}
    ]
