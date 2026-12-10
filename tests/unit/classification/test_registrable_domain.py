"""``RegistrableDomain`` and the offline suffix list (task T129; FR-033, FR-035; research R-49).

A lookup names a registrable domain (eTLD+1): a lowercase IDNA A-label of at most 253 characters
that equals its own registrable part by the public suffix list. The list is tldextract's bundled
snapshot; nothing is fetched from the network. A value is checked and never rewritten.
"""

from __future__ import annotations

import socket
from typing import Any

import pytest

from ogk.modules.classification.domain.registrable import InvalidDomain, RegistrableDomain
from ogk.modules.classification.infrastructure.suffix_list import BundledSuffixList

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-033", "FR-035")]


def parse(value: str) -> Any:
    return RegistrableDomain.parse(value, BundledSuffixList())


def issue_of(value: str) -> str:
    with pytest.raises(InvalidDomain) as raised:
        parse(value)
    issue: str = raised.value.issue
    return issue


@pytest.mark.parametrize(
    "value", ["example.com", "example.co.uk", "example.com.vn", "xn--bcher-kva.com", "1example.org"]
)
def test_a_registrable_domain_is_accepted_and_kept_as_sent(value: str) -> None:
    assert parse(value).value == value


@pytest.mark.parametrize(
    "value",
    [
        "Example.com",
        "example.com.",
        "bücher.com",
        "https://example.com",
        "example.com/x",
        "example.com:443",
        "1.2.3.44",
        "com",
        "",
        "a" * 64 + ".com",
        ("a" * 62 + ".") * 4 + "com",  # 256 characters
    ],
)
def test_a_value_that_is_not_a_normalised_hostname_is_invalid_hostname(value: str) -> None:
    assert issue_of(value) == "INVALID_HOSTNAME"


@pytest.mark.parametrize(
    "value", ["www.example.com", "a.b.example.co.uk", "co.uk", "com.vn", "example.notatld"]
)
def test_a_subdomain_a_bare_suffix_or_an_unknown_suffix_is_not_registrable(value: str) -> None:
    assert issue_of(value) == "NOT_REGISTRABLE"


def test_the_suffix_list_never_opens_a_network_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the suffix list must not use the network")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    assert parse("example.co.uk").value == "example.co.uk"
    assert issue_of("www.example.co.uk") == "NOT_REGISTRABLE"
