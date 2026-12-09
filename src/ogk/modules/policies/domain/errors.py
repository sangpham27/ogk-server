"""Policies errors: machine codes and safe context only, never submitted content."""

from __future__ import annotations

from ogk.shared.domain.errors import Conflict


class PolicyVersionConflict(Conflict):
    """``expected_version`` is not the current one (FR-041; R-46). The current version is the
    only context; 0 means the device has no active override."""

    def __init__(self, current_version: int) -> None:
        super().__init__(
            code="VERSION_CONFLICT",
            message="The policy was changed by another request. Reload it and retry.",
            context={"current_version": current_version},
        )
