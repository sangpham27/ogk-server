"""``RegistrableDomain`` (tasks T134; FR-033, FR-035; research R-49).

A registrable domain (eTLD+1) is a lowercase IDNA A-label of at most 253 characters, with no
scheme, port, path or trailing dot, whose last label is not all digits (no IP literal, R-55), and
which equals its own registrable part by the public suffix list. The value is checked, never
rewritten. The suffix list is a port: the infrastructure adapter uses an offline snapshot.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

from ogk.shared.domain.errors import InvalidValue

HOSTNAME = re.compile(r"(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}")


class SuffixList(Protocol):
    def registrable_part(self, host: str) -> str:
        """The host's eTLD+1, or ``""`` when it has none (a bare or unknown suffix)."""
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
    def parse(cls, value: str, suffixes: SuffixList) -> RegistrableDomain:
        if not HOSTNAME.fullmatch(value) or value.rsplit(".", 1)[-1].isdigit():
            raise InvalidDomain("INVALID_HOSTNAME")
        if suffixes.registrable_part(value) != value:
            raise InvalidDomain("NOT_REGISTRABLE")
        return cls(value)
