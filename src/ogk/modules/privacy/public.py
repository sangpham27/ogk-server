"""Public interface of the ``privacy`` module.

Other modules may import only this module (research R-05, R-33).
"""

from __future__ import annotations

from ogk.modules.privacy.infrastructure.reference_checker import InstructionReferences
from ogk.modules.privacy.infrastructure.usage_tombstones import (
    TombstoneUsageFilter,
    deleted_ranges,
)

__all__ = ["InstructionReferences", "TombstoneUsageFilter", "deleted_ranges"]
