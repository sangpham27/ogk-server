"""``device_policy_state``: created lazily, revision only ever + 1 (tasks T114; R-18, R-41, R-46).

- **Lazy**: ``policies`` creates a device's row with ``effective_revision = 1`` the first time it
  needs it (a policy fetch, a heartbeat's revision compare, a publish bump). Devices enrolled
  before User Story 3 need no backfill, and ``devices`` gains no dependency on ``policies``.
- **Bump**: one statement, ``effective_revision = effective_revision + 1``, never an assigned
  value, for exactly the devices named. The caller names the devices its ``DeviceScopeReader``
  reports ACTIVE in the same transaction (R-46). A bump also records the new inputs and drops the
  cached document; a device without a row gets one at revision 1.
- **Cache**: a compiled and signed document is stored only for the revision it was compiled for
  (``WHERE effective_revision = :rev``), so a concurrent bump is never cached under the old
  revision (R-42).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence

from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

from ogk.modules.policies.domain.effective import PolicySource
from ogk.modules.policies.domain.records import DevicePolicyState
from ogk.modules.policies.infrastructure.models import DevicePolicyStateRow, PolicyRow

__all__ = ["DevicePolicyState", "SqlDevicePolicyStateRepository"]


class SqlDevicePolicyStateRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, device_id: uuid.UUID) -> DevicePolicyState | None:
        row = self._session.execute(
            select(DevicePolicyStateRow, PolicyRow.scope)
            .join(PolicyRow, PolicyRow.id == DevicePolicyStateRow.policy_id)
            .where(DevicePolicyStateRow.device_id == device_id)
            .execution_options(populate_existing=True)
        ).one_or_none()
        if row is None:
            return None
        state, scope = row
        return DevicePolicyState(
            device_id=state.device_id,
            source=PolicySource(state.policy_id, scope, state.policy_version),
            effective_revision=state.effective_revision,
            classification_revision=state.classification_revision,
            exemption_revision=state.exemption_revision,
            compiled_revision=state.compiled_revision,
            compiled_document=state.compiled_document,
            signature=state.signature,
            signing_key_id=state.signing_key_id,
            updated_at=state.updated_at,
        )

    def ensure(
        self,
        device_id: uuid.UUID,
        source: PolicySource,
        *,
        classification_revision: int,
        exemption_revision: int,
        now: dt.datetime,
    ) -> DevicePolicyState:
        """The device's state, created at revision 1 if it has none (never a bump)."""
        self._create_missing([device_id], source, classification_revision, exemption_revision, now)
        state = self.get(device_id)
        if state is None:  # pragma: no cover - the row was just ensured in this transaction
            raise RuntimeError("device policy state missing after creation")
        return state

    def bump(
        self,
        device_ids: Sequence[uuid.UUID],
        source: PolicySource,
        *,
        classification_revision: int,
        exemption_revision: int,
        now: dt.datetime,
    ) -> None:
        """Raise the revision of exactly these devices by one, recording the new inputs."""
        if not device_ids:
            return
        self._session.execute(
            update(DevicePolicyStateRow)
            .where(DevicePolicyStateRow.device_id.in_(device_ids))
            .values(
                effective_revision=DevicePolicyStateRow.effective_revision + 1,
                policy_id=source.policy_id,
                policy_version=source.version,
                classification_revision=classification_revision,
                exemption_revision=exemption_revision,
                compiled_revision=None,
                compiled_document=None,
                signature=None,
                signing_key_id=None,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        self._create_missing(device_ids, source, classification_revision, exemption_revision, now)

    def cache(
        self,
        device_id: uuid.UUID,
        revision: int,
        document: bytes,
        signature: bytes,
        signing_key_id: str,
        *,
        now: dt.datetime,
    ) -> bool:
        """Store the signed document compiled for ``revision``; False if the revision moved."""
        result = self._session.execute(
            update(DevicePolicyStateRow)
            .where(
                DevicePolicyStateRow.device_id == device_id,
                DevicePolicyStateRow.effective_revision == revision,
            )
            .values(
                compiled_revision=revision,
                compiled_document=document,
                signature=signature,
                signing_key_id=signing_key_id,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        return bool(result.rowcount == 1)  # type: ignore[attr-defined]

    def _create_missing(
        self,
        device_ids: Sequence[uuid.UUID],
        source: PolicySource,
        classification_revision: int,
        exemption_revision: int,
        now: dt.datetime,
    ) -> None:
        self._session.execute(
            insert(DevicePolicyStateRow)
            .prefix_with("OR IGNORE")
            .values(
                [
                    {
                        "device_id": device_id,
                        "policy_id": source.policy_id,
                        "policy_version": source.version,
                        "effective_revision": 1,
                        "classification_revision": classification_revision,
                        "exemption_revision": exemption_revision,
                        "updated_at": now,
                    }
                    for device_id in device_ids
                ]
            )
        )
