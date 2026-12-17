"""The policies part of a deleted child's server data (US8, T267; FR-079a; research R-92).

``delete_child_policies`` runs in a ``privacy_deletions`` transaction: the devices' derived policy
state first (it names the governing policy without a cascade and holds the compiled document,
which is the child's data), then the child policy and every device override of the child.
Versions and their rules go with their policy through the cascade; ``policy_versions_no_delete``
allows that because the policy row is already gone when they are deleted. Policy audit records
are kept (FR-076a).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import delete

from ogk.modules.policies.infrastructure.models import DevicePolicyStateRow, PolicyRow
from ogk.platform.db.uow import UnitOfWork


def delete_child_policies(
    uow: UnitOfWork, child_id: uuid.UUID, device_ids: Sequence[uuid.UUID]
) -> int:
    """The number of policies deleted (the child policy and the device overrides)."""
    if not uow.is_write:
        raise RuntimeError("delete_child_policies needs a write unit of work")
    session = uow.session
    if device_ids:
        session.execute(
            delete(DevicePolicyStateRow).where(DevicePolicyStateRow.device_id.in_(list(device_ids)))
        )
    result = session.execute(delete(PolicyRow).where(PolicyRow.child_id == child_id))
    return int(result.rowcount)  # type: ignore[attr-defined]
