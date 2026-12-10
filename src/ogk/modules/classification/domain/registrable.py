"""Reducing a host to its registrable domain (tasks T134; FR-033, FR-035; research R-49, R-52).

Enforcement lets a dataset domain cover its subdomains (Contract Pack v1.3.9), so a lookup
accepts any normalised hostname and answers for its registrable domain (eTLD+1) by the public
suffix list: ``m.youtube.com`` is looked up as ``youtube.com``.

- A malformed host (not a lowercase IDNA A-label hostname of at most 253 characters, or with a
  scheme, port, path or trailing dot), an IP literal (last label all digits, R-55) and a bare
  public suffix (``co.uk``) are ``INVALID_HOSTNAME``.
- A host under a suffix the list does not know has no registrable domain in the dataset's sense;
  it is looked up as sent, and so is unclassified.

The strict "registrable domain only" rule for the dataset file stays in its gate test. The
suffix list is a port: the infrastructure adapter uses an offline snapshot.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from ogk.shared.domain.errors import InvalidValue

HOSTNAME = re.compile(r"(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}")


class SuffixList(Protocol):
    def public_suffix(self, host: str) -> str:
        """The host's public suffix, or ``""`` when the list does not know it."""
        ...

    def registrable_part(self, host: str) -> str:
        """The host's eTLD+1, or ``""`` when it has none."""
        ...


class InvalidDomain(InvalidValue):
    """422 ``VALIDATION_FAILED`` with ``field`` ``domain`` and the issue."""

    def __init__(self, issue: str, field: str = "domain") -> None:
        super().__init__(field, issue)
        self.issue = issue


@dataclass(frozen=True, slots=True)
class RegistrableDomain:
    value: str

    @classmethod
    def of_host(cls, host: str, suffixes: SuffixList) -> RegistrableDomain:
        """The registrable domain a host is classified under (the host itself when its suffix is
        unknown). Never rewrites case or form: a value that is not normalised is refused."""
        if not HOSTNAME.fullmatch(host) or host.rsplit(".", 1)[-1].isdigit():
            raise InvalidDomain("INVALID_HOSTNAME")
        if suffixes.public_suffix(host) == host:
            raise InvalidDomain("INVALID_HOSTNAME")  # a bare public suffix names no site
        return cls(suffixes.registrable_part(host) or host)
