"""FR-101 and FR-102 for event subjects (T149; research R-24 revised; Contract Pack v1.4.1).

An application subject follows the executable-name rule application rules use; a domain subject
is a hostname by the contract's rule (no IP literal) that equals its own registrable domain by
the bundled public suffix list (no subdomain, no bare suffix, no unknown suffix). The checks are
the policies module's, so a rule and an event agree on what a name is.
"""

from __future__ import annotations

from typing import Protocol

from ogk.modules.policies.public import app_value_issue, hostname_issue


class RegistrablePart(Protocol):
    def registrable_part(self, host: str) -> str: ...


class SubjectNameRules:
    def __init__(self, suffixes: RegistrablePart) -> None:
        self._suffixes = suffixes

    def is_executable(self, value: str) -> bool:
        return app_value_issue("EXE_NAME", value) is None

    def is_registrable_domain(self, value: str) -> bool:
        if hostname_issue(value) is not None:
            return False
        return self._suffixes.registrable_part(value) == value
