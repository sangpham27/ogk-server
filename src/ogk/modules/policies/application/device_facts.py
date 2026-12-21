"""What other modules may ask about a device's policy, inside their unit of work (tasks T116,
T318; R-18, R-42, R-45). Exposed through ``policies/public.py``.

- ``revision_for_sync``: the device's effective revision for the heartbeat's compare (US3.14). A
  document cached under a signing key id other than the active one counts as behind: the
  revision is raised by one here (as the signed fetch would), so ``sync_required`` reaches a
  heartbeat-only agent after a key rotation, and its next fetch gets new bytes under a new ETag.
  A device without a state row is at revision 1; reading never creates the row.
- ``facts``: the read model's inputs (``Device.connectivity``): the effective revision and the
  governing version's weekday and weekend quotas. Read-only.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.application.queries import INITIAL_REVISION, governing
from ogk.modules.policies.domain.effective import PolicySource
from ogk.modules.policies.domain.records import DevicePolicyState
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound

SATURDAY = 5  # Python's date.weekday(): Monday is 0, Saturday 5, Sunday 6


def signed_elsewhere(state: DevicePolicyState, key_id: str) -> bool:
    """A document cached under another key id: the key was rotated since (R-42)."""
    return state.signing_key_id is not None and state.signing_key_id != key_id


@dataclass(frozen=True, slots=True)
class PolicyFacts:
    effective_revision: int
    weekday_quota_min: int | None  # None: no governing policy (the child is being deleted)
    weekend_quota_min: int | None


class DevicePolicyFacts:
    def __init__(self, ctx: PoliciesContext) -> None:
        self._ctx = ctx

    def revision_for_sync(
        self, uow: UnitOfWork, *, device_id: uuid.UUID, child_id: uuid.UUID
    ) -> int:
        """Call inside a write unit of work (it may raise the revision)."""
        ctx = self._ctx
        state = ctx.states(uow).get(device_id)
        if state is None:
            return INITIAL_REVISION
        if not signed_elsewhere(state, ctx.signer.key_id):
            return state.effective_revision
        policy, _ = governing(ctx, uow, child_id, device_id)
        revisions = ctx.system_revisions(uow)
        ctx.states(uow).bump(
            [device_id],
            PolicySource(policy.id, policy.scope, policy.current_version),
            classification_revision=revisions.classification,
            exemption_revision=revisions.exemptions,
            now=ctx.clock.now(),
        )
        return state.effective_revision + 1

    def facts(self, uow: UnitOfWork, *, device_id: uuid.UUID, child_id: uuid.UUID) -> PolicyFacts:
        ctx = self._ctx
        state = ctx.states(uow).get(device_id)
        revision = INITIAL_REVISION if state is None else state.effective_revision
        try:
            policy, _ = governing(ctx, uow, child_id, device_id)
        except NotFound:
            return PolicyFacts(revision, None, None)
        version = ctx.policies(uow).version(policy.id, policy.current_version)
        if version is None:  # pragma: no cover - the current version always exists
            return PolicyFacts(revision, None, None)
        quota = version.content.quota
        return PolicyFacts(revision, quota.weekday_min, quota.weekend_min)

    def screen_time_quota_today(
        self, uow: UnitOfWork, *, device_id: uuid.UUID, child_id: uuid.UUID, local_date: dt.date
    ) -> int | None:
        """Today's screen-time quota in seconds for the device's governing policy (T455; FR-068):
        the weekend quota on Saturday or Sunday, else the weekday quota, in the child's local
        time zone. None when no policy governs (the child is being deleted); the caller restricts
        this to the child's ACTIVE devices. Read-only."""
        facts = self.facts(uow, device_id=device_id, child_id=child_id)
        is_weekend = local_date.weekday() >= SATURDAY
        minutes = facts.weekend_quota_min if is_weekend else facts.weekday_quota_min
        return None if minutes is None else minutes * 60
