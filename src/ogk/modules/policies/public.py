"""Public interface of the ``policies`` module.

Other modules may import only this module (research R-05, R-33). ``devices`` implements the
``DeviceScopeReader`` port with ``DeviceScope`` values (T111). ``DevicePolicyFacts`` answers a
device's effective revision (heartbeat compare, key rotation included) and the governing quotas
(the ``Device`` read model), inside the caller's unit of work (T116, T318).
``PolicyMembership`` answers which policies an activity event may name (T148), and
``app_value_issue`` / ``hostname_issue`` are the FR-101 and FR-102 checks event subjects reuse;
``reason_issue`` is the rule-reason check a decision note on a child request reuses (US10).
"""

from __future__ import annotations

from ogk.modules.policies.application.device_facts import DevicePolicyFacts, PolicyFacts
from ogk.modules.policies.application.ports import DeviceScope, DeviceScopeReader
from ogk.modules.policies.domain.content import app_value_issue, hostname_issue, reason_issue
from ogk.modules.policies.infrastructure.child_eraser import delete_child_policies
from ogk.modules.policies.infrastructure.membership import PolicyMembership

__all__ = [
    "DevicePolicyFacts",
    "DeviceScope",
    "DeviceScopeReader",
    "PolicyFacts",
    "PolicyMembership",
    "app_value_issue",
    "delete_child_policies",
    "hostname_issue",
    "reason_issue",
]
