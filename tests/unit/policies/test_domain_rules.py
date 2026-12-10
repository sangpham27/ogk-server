"""Domain rules (task T131; US4.8, US4.9; FR-102, research R-55).

Lock-in for everything User Story 3 already refuses. An IP literal whose last label has two or
more digits (``1.2.3.44``) passed the US3 hostname pattern; since T136 any host whose last label
is all digits is refused (it was red until then).
"""

from __future__ import annotations

from typing import Any

import pytest

from ogk.modules.policies.domain.validator import PolicyValidator
from tests.unit.policies.test_validator import NO_EXEMPTIONS, details, valid

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-032", "FR-102")]


def with_domain(**rule: Any) -> dict[str, Any]:
    content = valid()
    content["domains"][0].update(rule)
    return content


def refused_as_hostname(domain: str) -> list[dict[str, Any]]:
    return details(with_domain(domain=domain))


HOSTNAME_ISSUE = [{"field": "content.domains[0].domain", "issue": "INVALID_HOSTNAME"}]


@pytest.mark.parametrize(
    "domain",
    [
        "Example.com",
        "example.com.",
        "bücher.example",
        "https://example.com/x",
        "example.com/x",
        "example.com:443",
        "a..example",
        ".example.com",
        "example",
        "a" * 64 + ".example",
        ("a" * 62 + ".") * 4 + "example",  # 260 characters
        "10.0.0.1",
        "1.2.3.4",
    ],
)
def test_a_domain_that_is_not_normalised_is_refused(domain: str) -> None:
    """US4.8: upper case, a trailing dot, Unicode, a scheme, path or port, an empty label, a
    single label, a label over 63, a name over 253 and a short IP literal are refused."""
    assert refused_as_hostname(domain) == HOSTNAME_ISSUE


@pytest.mark.parametrize("domain", ["1.2.3.44", "192.168.100.200", "8.8.8.88", "example.123"])
def test_a_host_whose_last_label_is_all_digits_is_refused(domain: str) -> None:
    """US4.8, R-55: an IP literal is refused whatever its last label's length; no top-level
    domain is all digits, so any all-digit last label is refused too."""
    assert refused_as_hostname(domain) == HOSTNAME_ISSUE


@pytest.mark.parametrize(
    "domain", ["example.com", "xn--bcher-kva.example", "a-b.c-d.example", "1example.com", "x.y9z"]
)
def test_a_valid_domain_is_kept_exactly_as_sent(domain: str) -> None:
    """FR-102: valid values (punycode included, digits inside labels allowed) are never
    rewritten."""
    stored = PolicyValidator().validate(with_domain(domain=domain), NO_EXEMPTIONS).content
    assert stored.to_dict()["domains"][0]["domain"] == domain


def test_the_same_domain_allowed_and_blocked_is_a_duplicate() -> None:
    """US4.9 (Contract Pack v1.3.3): the same domain twice is `DUPLICATE`, whatever the action
    or the subdomain flag."""
    content = valid()
    first = content["domains"][0]
    content["domains"].append(dict(first, action="ALLOW", include_subdomains=False))
    assert details(content) == [{"field": "content.domains[1].domain", "issue": "DUPLICATE"}]
