"""The policies use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.policies.application.child_view import ChildViewPolicy
from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.application.default_policy import CreateDefaultChildPolicy
from ogk.modules.policies.application.device_facts import DevicePolicyFacts
from ogk.modules.policies.application.publish import (
    PublishChildPolicy,
    PublishDeviceOverride,
    RemoveDeviceOverride,
)
from ogk.modules.policies.application.queries import PolicyQueries
from ogk.modules.policies.application.signed_policy import GetSignedDevicePolicy


@dataclass
class PoliciesServices:
    ctx: PoliciesContext
    publish_child: PublishChildPolicy = field(init=False)
    publish_override: PublishDeviceOverride = field(init=False)
    remove_override: RemoveDeviceOverride = field(init=False)
    default_policy: CreateDefaultChildPolicy = field(init=False)
    queries: PolicyQueries = field(init=False)
    child_view: ChildViewPolicy = field(init=False)
    signed_policy: GetSignedDevicePolicy = field(init=False)
    facts: DevicePolicyFacts = field(init=False)

    def __post_init__(self) -> None:
        self.publish_child = PublishChildPolicy(self.ctx)
        self.publish_override = PublishDeviceOverride(self.ctx)
        self.remove_override = RemoveDeviceOverride(self.ctx)
        self.default_policy = CreateDefaultChildPolicy(self.ctx)
        self.queries = PolicyQueries(self.ctx)
        self.child_view = ChildViewPolicy(self.ctx)
        self.signed_policy = GetSignedDevicePolicy(self.ctx)
        self.facts = DevicePolicyFacts(self.ctx)
