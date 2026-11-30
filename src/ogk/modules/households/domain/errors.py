"""Households errors. They carry machine codes and safe server-side values only."""

from __future__ import annotations

from ogk.shared.domain.errors import Conflict


class VersionConflict(Conflict):
    def __init__(self, current_version: int) -> None:
        super().__init__(
            code="VERSION_CONFLICT",
            message="The child profile was changed by another request. Reload and retry.",
            context={"current_version": current_version},
        )
