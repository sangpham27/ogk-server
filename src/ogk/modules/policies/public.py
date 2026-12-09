"""Public interface of the ``policies`` module.

Other modules may import only this module (research R-05, R-33). ``devices`` implements the
``DeviceScopeReader`` port with ``DeviceScope`` values (T111). ``DevicePolicyFacts`` answers a
device's effective revision (heartbeat compare, key rotation included) and the governing quotas
(the ``Device`` read model), inside the caller's unit of work (T116, T318).
"""

from __future__ import annotations

from ogk.modules.policies.application.device_facts import DevicePolicyFacts, PolicyFacts
from ogk.modules.policies.application.ports import DeviceScope, DeviceScopeReader

__all__ = ["DevicePolicyFacts", "DeviceScope", "DeviceScopeReader", "PolicyFacts"]
