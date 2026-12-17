"""Publishing child policies and device overrides (tasks T110; FR-023 - FR-042, FR-097, FR-100;
ADR-0008, ADR-0009; R-40, R-46).

Each use case is one write unit of work (``BEGIN IMMEDIATE``, R-03), so publishes, override
changes and revocations are serialized:

1. ownership: another household's child or device is answered like a missing one (404);
2. validation against the current exemption set (422, nothing written);
3. the conditional version update (409 ``VERSION_CONFLICT`` with the current version otherwise);
4. one policy-audit record with full canonical-JSON snapshots (R-40);
5. the revision bump, ``effective_revision + 1``, for the devices the change governs that the
   ``DeviceScopeReader`` reports ACTIVE: a child publish raises the child's ACTIVE devices without
   an active override (an override governs those); an override set or removal raises its device
   only. REVOKED and REMOVED devices are never raised. A device without a state row is at its
   initial revision 1 and is raised to 2 like any other.

The caller resolves the client IP into the ``AuditContext`` before calling (503 otherwise), so a
request without an address writes nothing. After commit, the ``PolicyChangeNotifier`` is told
of every raised device; until the device gateway exists (T123) that is a no-op.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any

from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.application.ports import REMOVED, DeviceScope
from ogk.modules.policies.application.queries import current_exemptions
from ogk.modules.policies.domain.content import PolicyContent
from ogk.modules.policies.domain.effective import PolicySource
from ogk.modules.policies.domain.errors import PolicyVersionConflict
from ogk.modules.policies.domain.exemptions import ExemptedResource
from ogk.modules.policies.domain.records import StoredPolicy, StoredVersion
from ogk.modules.policies.domain.validator import PolicyValidator, PolicyWarning
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import NotFound
from ogk.shared.domain.value_objects import ParentScope

CHILD = "CHILD"
DEVICE = "DEVICE"


@dataclass(frozen=True, slots=True)
class AffectedDevice:
    device_id: uuid.UUID
    effective_revision: int


@dataclass(frozen=True, slots=True)
class Published:
    policy: StoredPolicy
    version: StoredVersion
    warnings: tuple[PolicyWarning, ...]
    affected: tuple[AffectedDevice, ...]
    exemptions: tuple[ExemptedResource, ...]  # for the returned policy view (FR-110)


class _PolicyWriter:
    """What the three write use cases share."""

    def __init__(self, ctx: PoliciesContext) -> None:
        self._ctx = ctx
        self._validator = PolicyValidator()

    def _validate(
        self, uow: UnitOfWork, raw: Any
    ) -> tuple[PolicyContent, tuple[PolicyWarning, ...]]:
        outcome = self._validator.validate(raw, self._ctx.exemptions(uow).current())
        return outcome.content, tuple(outcome.warnings)

    def _owned_device(
        self, uow: UnitOfWork, scope: ParentScope, device_id: uuid.UUID
    ) -> DeviceScope:
        device = self._ctx.devices.device(uow, scope.parent_id, device_id)
        if device is None or device.status == REMOVED:
            raise NotFound()
        return device

    def _child_policy(
        self, uow: UnitOfWork, scope: ParentScope, child_id: uuid.UUID
    ) -> StoredPolicy:
        policy = self._ctx.policies(uow).active_child_policy(child_id)
        if policy is None or policy.parent_id != scope.parent_id:
            raise NotFound()
        if not self._ctx.children.belongs_to(uow, scope, child_id):  # deleted (US8, R-92)
            raise NotFound()
        return policy

    def _audit(
        self,
        uow: UnitOfWork,
        audit: AuditContext,
        policy: StoredPolicy,
        *,
        action: str,
        version: int,
        previous: dict[str, Any] | None,
        new: dict[str, Any],
    ) -> None:
        self._ctx.audit.record_policy_change(
            uow,
            audit,
            parent_id=policy.parent_id,
            child_id=policy.child_id,
            policy_id=policy.id,
            device_id=policy.device_id,
            action=action,
            policy_version=version,
            previous_value=previous,
            new_value=new,
        )

    def _raise(
        self,
        uow: UnitOfWork,
        device_ids: Sequence[uuid.UUID],
        before: dict[uuid.UUID, PolicySource],
        after: PolicySource,
    ) -> tuple[AffectedDevice, ...]:
        """``effective_revision + 1`` for exactly these devices; ``before`` is the source each one
        was governed by, used only when the device has no state row yet (revision 1)."""
        if not device_ids:
            return ()
        ctx = self._ctx
        states = ctx.states(uow)
        revisions = ctx.system_revisions(uow)
        inputs = {
            "classification_revision": revisions.classification,
            "exemption_revision": revisions.exemptions,
        }
        now = ctx.clock.now()
        for device_id in device_ids:
            states.ensure(device_id, before[device_id], now=now, **inputs)
        states.bump(device_ids, after, now=now, **inputs)
        affected = []
        for device_id in sorted(device_ids):
            state = states.get(device_id)
            if state is None:  # pragma: no cover - ensured above in this transaction
                raise RuntimeError("device policy state missing after the bump")
            affected.append(AffectedDevice(device_id, state.effective_revision))
        notifier = ctx.notifier
        for item in affected:
            uow.on_commit(partial(notifier.policy_updated, item.device_id, item.effective_revision))
        return tuple(affected)

    def _policy(self, uow: UnitOfWork, policy_id: uuid.UUID) -> StoredPolicy:
        stored = self._ctx.policies(uow).get(policy_id)
        if stored is None:  # pragma: no cover - the policy was just read or written
            raise RuntimeError("policy missing")
        return stored

    def _version(self, uow: UnitOfWork, policy_id: uuid.UUID, number: int) -> StoredVersion:
        stored = self._ctx.policies(uow).version(policy_id, number)
        if stored is None:  # pragma: no cover - the version was just read or written
            raise RuntimeError("policy version missing")
        return stored


class PublishChildPolicy(_PolicyWriter):
    def execute(
        self,
        scope: ParentScope,
        audit: AuditContext,
        child_id: uuid.UUID,
        *,
        expected_version: int,
        content: Any,
    ) -> Published:
        ctx = self._ctx

        def publish(uow: UnitOfWork) -> Published:
            policies = ctx.policies(uow)
            policy = self._child_policy(uow, scope, child_id)
            new_content, warnings = self._validate(uow, content)
            previous = self._version(uow, policy.id, policy.current_version)
            number = policies.publish(
                policy_id=policy.id,
                expected_version=expected_version,
                version_id=ctx.ids.new_id(),
                content=new_content,
                created_by=audit.actor_user_id,
                now=ctx.clock.now(),
            )
            if number is None:
                raise PolicyVersionConflict(policies.current_version(policy.id))
            self._audit(
                uow,
                audit,
                policy,
                action="POLICY_PUBLISHED",
                version=number,
                previous=previous.content.to_dict(),
                new=new_content.to_dict(),
            )
            governed = [
                d
                for d in ctx.devices.active_devices(uow, scope.parent_id, child_id)
                if policies.active_override(d) is None
            ]
            old = PolicySource(policy.id, CHILD, policy.current_version)
            affected = self._raise(
                uow, governed, dict.fromkeys(governed, old), PolicySource(policy.id, CHILD, number)
            )
            stored = self._policy(uow, policy.id)
            return Published(
                stored,
                self._version(uow, policy.id, number),
                warnings,
                affected,
                current_exemptions(ctx, uow),
            )

        return ctx.uow.run(publish)


class PublishDeviceOverride(_PolicyWriter):
    """``expected_version`` 0 creates the override (version 1); otherwise it publishes the next
    version of the active override. A mismatch is 409 with the current version (0: none)."""

    def execute(
        self,
        scope: ParentScope,
        audit: AuditContext,
        device_id: uuid.UUID,
        *,
        expected_version: int,
        content: Any,
    ) -> Published:
        ctx = self._ctx

        def publish(uow: UnitOfWork) -> Published:
            policies = ctx.policies(uow)
            device = self._owned_device(uow, scope, device_id)
            child_policy = self._child_policy(uow, scope, device.child_id)
            override = policies.active_override(device_id)
            new_content, warnings = self._validate(uow, content)
            current = 0 if override is None else override.current_version
            if expected_version != current:
                raise PolicyVersionConflict(current)
            now = ctx.clock.now()
            if override is None:
                policy_id = ctx.ids.new_id()
                policies.create(
                    policy_id=policy_id,
                    parent_id=scope.parent_id,
                    child_id=device.child_id,
                    scope=DEVICE,
                    device_id=device_id,
                    version_id=ctx.ids.new_id(),
                    content=new_content,
                    created_by=audit.actor_user_id,
                    now=now,
                )
                number, action, previous = 1, "OVERRIDE_CREATED", None
                old = PolicySource(child_policy.id, CHILD, child_policy.current_version)
            else:
                policy_id = override.id
                previous = self._version(uow, policy_id, current).content.to_dict()
                published = policies.publish(
                    policy_id=policy_id,
                    expected_version=expected_version,
                    version_id=ctx.ids.new_id(),
                    content=new_content,
                    created_by=audit.actor_user_id,
                    now=now,
                )
                if published is None:  # pragma: no cover - checked above under the write lock
                    raise PolicyVersionConflict(policies.current_version(policy_id))
                number, action = published, "POLICY_PUBLISHED"
                old = PolicySource(policy_id, DEVICE, current)
            stored = self._policy(uow, policy_id)
            self._audit(
                uow,
                audit,
                stored,
                action=action,
                version=number,
                previous=previous,
                new=new_content.to_dict(),
            )
            raised = [device_id] if device.active else []
            affected = self._raise(
                uow, raised, dict.fromkeys(raised, old), PolicySource(policy_id, DEVICE, number)
            )
            return Published(
                stored,
                self._version(uow, policy_id, number),
                warnings,
                affected,
                current_exemptions(ctx, uow),
            )

        return ctx.uow.run(publish)


class RemoveDeviceOverride(_PolicyWriter):
    """Retire the active override: the device falls back to its child's policy with a strictly
    higher revision (FR-097). No active override is 404."""

    def execute(self, scope: ParentScope, audit: AuditContext, device_id: uuid.UUID) -> None:
        ctx = self._ctx

        def remove(uow: UnitOfWork) -> None:
            policies = ctx.policies(uow)
            device = self._owned_device(uow, scope, device_id)
            override = policies.active_override(device_id)
            if override is None:
                raise NotFound()
            child_policy = self._child_policy(uow, scope, device.child_id)
            previous = self._version(uow, override.id, override.current_version)
            policies.retire(override.id, ctx.clock.now())
            self._audit(
                uow,
                audit,
                override,
                action="OVERRIDE_REMOVED",
                version=override.current_version,
                previous=previous.content.to_dict(),
                new={
                    "governed_by": {
                        "policy_id": str(child_policy.id),
                        "version": child_policy.current_version,
                    }
                },
            )
            raised = [device_id] if device.active else []
            old = PolicySource(override.id, DEVICE, override.current_version)
            self._raise(
                uow,
                raised,
                dict.fromkeys(raised, old),
                PolicySource(child_policy.id, CHILD, child_policy.current_version),
            )

        ctx.uow.run(remove)
