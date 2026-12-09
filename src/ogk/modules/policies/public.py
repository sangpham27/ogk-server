"""Public interface of the ``policies`` module.

Other modules may import only this module (research R-05, R-33). ``devices`` implements the
``DeviceScopeReader`` port with ``DeviceScope`` values (T111).
"""

from __future__ import annotations

from ogk.modules.policies.application.ports import DeviceScope, DeviceScopeReader

__all__ = ["DeviceScope", "DeviceScopeReader"]
