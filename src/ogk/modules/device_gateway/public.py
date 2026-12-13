"""Public interface of the ``device_gateway`` module.

Other modules may import only this module (research R-05, R-33). The composition root binds the
adapters below to the ``devices``, ``policies`` and ``commands`` ports.
"""

from __future__ import annotations

from ogk.modules.device_gateway.adapters import (
    CommandPushNotifier,
    PolicyPushNotifier,
    SocketTerminator,
)
from ogk.modules.device_gateway.registry import CLOCK_SKEW, ConnectionRegistry

__all__ = [
    "CLOCK_SKEW",
    "CommandPushNotifier",
    "ConnectionRegistry",
    "PolicyPushNotifier",
    "SocketTerminator",
]
