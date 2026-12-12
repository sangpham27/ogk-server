"""Event subjects use the FR-101 and FR-102 rules of the policies module and the bundled public
suffix list (task T149; research R-24 revised; Contract Pack v1.4.1)."""

from __future__ import annotations

import pytest

from ogk.modules.activity.infrastructure.name_rules import SubjectNameRules
from ogk.modules.classification.infrastructure.suffix_list import BundledSuffixList

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-050")]

RULES = SubjectNameRules(BundledSuffixList())


@pytest.mark.parametrize("value", ["minecraft.exe", "steam.exe", "a-b_c.exe"])
def test_executable_names_follow_fr_101(value: str) -> None:
    assert RULES.is_executable(value)


@pytest.mark.parametrize(
    "value", ["Minecraft.exe", "minecraft", ".exe", r"c:\x.exe", "dir/x.exe", "x.exe\n"]
)
def test_other_names_are_not_executables(value: str) -> None:
    assert not RULES.is_executable(value)


@pytest.mark.parametrize("value", ["example.org", "youtube.com", "bbc.co.uk", "xn--bcher-kva.de"])
def test_registrable_domains_are_accepted(value: str) -> None:
    assert RULES.is_registrable_domain(value)


@pytest.mark.parametrize(
    "value",
    [
        "www.example.org",
        "m.youtube.com",
        "co.uk",
        "com",
        "example.org.",
        "Example.org",
        "192.168.1.10",
        "https://example.org",
        "example.org/path",
        "example.org:443",
        "bücher.de",
        "",
    ],
)
def test_anything_but_a_registrable_domain_is_refused(value: str) -> None:
    assert not RULES.is_registrable_domain(value)
