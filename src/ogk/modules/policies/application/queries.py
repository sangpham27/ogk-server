"""Read use cases: the child policy, its versions, a device's policy view (tasks T110; US3.8).

Read-only units of work: reading never creates a ``device_policy_state`` row, so a device that
has none is reported at its initial revision 1 (R-18). Another household's child or device, and
a REMOVED device, are 404 (NFR-004).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.application.ports import REMOVED
from ogk.modules.policies.domain.exemptions import ExemptedResource
from ogk.modules.policies.domain.records import StoredPolicy, StoredVersion
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound
from ogk.shared.domain.value_objects import ParentScope

INITIAL_REVISION = 1


@dataclass(frozen=True, slots=True)
class PolicyAtVersion:
    policy: StoredPolicy
    version: StoredVersion
    # The current exemption set, sorted by (kind, value): shown with every view (FR-110, R-54).
    exemptions: tuple[ExemptedResource, ...]


@dataclass(frozen=True, slots=True)
class DevicePolicy:
    device_id: uuid.UUID
    source: PolicyAtVersion
    has_override: bool
    effective_revision: int
    applied_effective_revision: int | None


def owned_child_policy(
    ctx: PoliciesContext, uow: UnitOfWork, scope: ParentScope, child_id: uuid.UUID
) -> StoredPolicy:
    policy = ctx.policies(uow).active_child_policy(child_id)
    if policy is None or policy.parent_id != scope.parent_id:
        raise NotFound()
    if not ctx.children.belongs_to(uow, scope, child_id):  # deleted (US8, R-92)
        raise NotFound()
    return policy


def at_version(
    ctx: PoliciesContext, uow: UnitOfWork, policy: StoredPolicy, number: int
) -> PolicyAtVersion:
    stored = ctx.policies(uow).version(policy.id, number)
    if stored is None:
        raise NotFound()
    return PolicyAtVersion(policy, stored, current_exemptions(ctx, uow))


def current_exemptions(ctx: PoliciesContext, uow: UnitOfWork) -> tuple[ExemptedResource, ...]:
    return ctx.exemptions(uow).current().items


def governing(
    ctx: PoliciesContext, uow: UnitOfWork, child_id: uuid.UUID, device_id: uuid.UUID
) -> tuple[StoredPolicy, bool]:
    """The device's active override, otherwise its child's policy; True for the override."""
    policies = ctx.policies(uow)
    override = policies.active_override(device_id)
    if override is not None:
        return override, True
    child = policies.active_child_policy(child_id)
    if child is None:
        raise NotFound()
    return child, False


class PolicyQueries:
    def __init__(self, ctx: PoliciesContext) -> None:
        self._ctx = ctx

    def child_policy(self, scope: ParentScope, child_id: uuid.UUID) -> PolicyAtVersion:
        def read(uow: UnitOfWork) -> PolicyAtVersion:
            policy = owned_child_policy(self._ctx, uow, scope, child_id)
            return at_version(self._ctx, uow, policy, policy.current_version)

        return self._ctx.uow.run(read, write=False)

    def child_policy_version(
        self, scope: ParentScope, child_id: uuid.UUID, number: int
    ) -> PolicyAtVersion:
        def read(uow: UnitOfWork) -> PolicyAtVersion:
            policy = owned_child_policy(self._ctx, uow, scope, child_id)
            return at_version(self._ctx, uow, policy, number)

        return self._ctx.uow.run(read, write=False)

    def child_policy_versions(
        self, scope: ParentScope, child_id: uuid.UUID, *, before: int | None, limit: int
    ) -> tuple[list[PolicyAtVersion], bool]:
        """Newest first; True when more versions follow the page."""

        def read(uow: UnitOfWork) -> tuple[list[PolicyAtVersion], bool]:
            policy = owned_child_policy(self._ctx, uow, scope, child_id)
            found = self._ctx.policies(uow).versions_page(policy.id, before=before, limit=limit + 1)
            exemptions = current_exemptions(self._ctx, uow)
            page = [PolicyAtVersion(policy, v, exemptions) for v in found[:limit]]
            return page, len(found) > limit

        return self._ctx.uow.run(read, write=False)

    def device_policy(self, scope: ParentScope, device_id: uuid.UUID) -> DevicePolicy:
        def read(uow: UnitOfWork) -> DevicePolicy:
            device = self._ctx.devices.device(uow, scope.parent_id, device_id)
            if device is None or device.status == REMOVED:
                raise NotFound()
            policy, has_override = governing(self._ctx, uow, device.child_id, device_id)
            state = self._ctx.states(uow).get(device_id)
            return DevicePolicy(
                device_id=device_id,
                source=at_version(self._ctx, uow, policy, policy.current_version),
                has_override=has_override,
                effective_revision=INITIAL_REVISION if state is None else state.effective_revision,
                applied_effective_revision=device.applied_effective_revision,
            )

        return self._ctx.uow.run(read, write=False)
