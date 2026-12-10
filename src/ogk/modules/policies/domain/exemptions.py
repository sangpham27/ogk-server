"""Permanently exempted resources (FR-038; data-model.md §3.5 ``exempted_resources``; R-19).

The set is global and admin-managed. Every delivered document carries it, so exempted resources
stay reachable offline and under every lock state.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

EXEMPTION_KINDS = ("EXE_NAME", "SHA256", "DOMAIN")
EXEMPTION_PURPOSES = ("EDUCATION", "EMERGENCY")


@dataclass(frozen=True, slots=True)
class ExemptedResource:
    kind: str
    value: str
    include_subdomains: bool
    purpose: str
    label: str
    # The stored row's id, shown in the policy views (FR-110); not part of the document or of
    # equality, so a compiled document never depends on it.
    id: uuid.UUID | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if self.kind not in EXEMPTION_KINDS:
            raise ValueError("unknown exemption kind")
        if self.purpose not in EXEMPTION_PURPOSES:
            raise ValueError("unknown exemption purpose")
        if self.include_subdomains and self.kind != "DOMAIN":
            raise ValueError("only a domain exemption covers subdomains")

    def covers_host(self, host: str) -> bool:
        """True if this domain exemption keeps ``host`` reachable."""
        return self.kind == "DOMAIN" and (
            host == self.value or (self.include_subdomains and host.endswith("." + self.value))
        )

    @property
    def sort_key(self) -> tuple[str, str]:
        return (self.kind, self.value)

    def to_document(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "value": self.value,
            "include_subdomains": self.include_subdomains,
            "purpose": self.purpose,
        }


@dataclass(frozen=True, slots=True)
class ExemptionSet:
    """The exemption set at one ``system_revisions('exemptions')`` revision."""

    revision: int
    items: tuple[ExemptedResource, ...]

    def __post_init__(self) -> None:
        if self.revision < 0:
            raise ValueError("an exemption revision is not negative")
        object.__setattr__(self, "items", tuple(sorted(self.items, key=lambda e: e.sort_key)))
