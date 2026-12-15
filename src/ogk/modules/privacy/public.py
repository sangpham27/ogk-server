"""Public interface of the ``privacy`` module.

Other modules may import only this module (research R-05, R-33).
"""

from __future__ import annotations

from ogk.modules.privacy.application.confirm import DeviceInstructions
from ogk.modules.privacy.domain.deletion import Confirmation, InstructionMessage
from ogk.modules.privacy.infrastructure.device_deactivation import CloseOpenInstructions
from ogk.modules.privacy.infrastructure.reference_checker import InstructionReferences
from ogk.modules.privacy.infrastructure.usage_tombstones import (
    TombstoneUsageFilter,
    deleted_ranges,
)

__all__ = [
    "CloseOpenInstructions",
    "Confirmation",
    "DeviceInstructions",
    "InstructionMessage",
    "InstructionReferences",
    "TombstoneUsageFilter",
    "deleted_ranges",
]
