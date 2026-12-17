"""A host reduced to its registrable domain (task T129, revised 2026-12-10; FR-033, FR-035).

A lookup matches enforcement, where a dataset domain covers its subdomains (Contract Pack
v1.3.9): any normalised hostname is accepted and reduced to its registrable domain (eTLD+1) by
the public suffix list, so ``m.youtube.com`` is looked up as ``youtube.com``. A malformed host,
an IP literal and a bare public suffix are ``INVALID_HOSTNAME``; a host under a suffix the list
does not know is kept as sent (it is unclassified). The list is tldextract's bundled snapshot;
nothing is fetched from the network. A value is checked and never rewritten in case or form.
"""

from __future__ import annotations

import socket
from typing import Any

import pytest

from ogk.modules.classification.domain.registrable import InvalidDomain, RegistrableDomain
from ogk.modules.classification.infrastructure.suffix_list import BundledSuffixList

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-033", "FR-035", "FR-133")]


def reduce(host: str) -> str:
    value: str = RegistrableDomain.of_host(host, BundledSuffixList()).value
    return value


def issue_of(host: str) -> str:
    with pytest.raises(InvalidDomain) as raised:
        reduce(host)
    issue: str = raised.value.issue
    return issue


@pytest.mark.parametrize(
    "host", ["example.com", "example.co.uk", "example.com.vn", "xn--bcher-kva.com", "1example.org"]
)
def test_a_registrable_domain_is_its_own_lookup_key(host: str) -> None:
    assert reduce(host) == host


@pytest.mark.parametrize(
    ("host", "registrable"),
    [
        ("m.youtube.com", "youtube.com"),
        ("www.example.com", "example.com"),
        ("a.b.example.co.uk", "example.co.uk"),
        ("hoc.example.com.vn", "example.com.vn"),
    ],
)
def test_a_subdomain_is_reduced_to_its_registrable_domain(host: str, registrable: str) -> None:
    assert reduce(host) == registrable


@pytest.mark.parametrize("host", ["example.notatld", "a.b.example.notatld"])
def test_a_host_under_an_unknown_suffix_is_kept_as_sent(host: str) -> None:
    """Not an error: such a host is simply not in the dataset, so it is unclassified."""
    assert reduce(host) == host


@pytest.mark.parametrize(
    "host",
    [
        "Example.com",
        "M.youtube.com",
        "example.com.",
        "bücher.com",
        "https://example.com",
        "example.com/x",
        "example.com:443",
        "1.2.3.44",
        "10.0.0.1",
        "com",
        "co.uk",
        "com.vn",
        "",
        "a" * 64 + ".com",
        ("a" * 62 + ".") * 4 + "com",  # 256 characters
    ],
)
def test_a_malformed_host_an_ip_literal_or_a_bare_suffix_is_invalid_hostname(host: str) -> None:
    assert issue_of(host) == "INVALID_HOSTNAME"


def test_the_suffix_list_never_opens_a_network_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the suffix list must not use the network")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    assert reduce("www.example.co.uk") == "example.co.uk"
    assert issue_of("co.uk") == "INVALID_HOSTNAME"
