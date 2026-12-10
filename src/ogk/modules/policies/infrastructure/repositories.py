"""SQL policy and version repository (data-model.md §3.4; R-18, R-46).

Versions are copy-on-write: every publish inserts a whole new immutable version (its quota,
schedule and SafeSearch columns, its six category rows and its rule rows) and never changes an
older one (a trigger blocks it). The publish itself is the conditional
``UPDATE policies SET current_version = current_version + 1 WHERE id = :id AND current_version =
:expected``; when no row changes, the caller answers ``409 VERSION_CONFLICT`` and nothing is
written.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ogk.modules.policies.domain.content import (
    AppRule,
    CategorySettings,
    DomainRule,
    PolicyContent,
    ScreenTimeQuota,
    WeeklySchedule,
)
from ogk.modules.policies.domain.records import StoredPolicy, StoredVersion, content_hash
from ogk.modules.policies.infrastructure.models import (
    PolicyAppRuleRow,
    PolicyCategorySettingRow,
    PolicyDomainRuleRow,
    PolicyRow,
    PolicyVersionRow,
)


def _policy(row: PolicyRow) -> StoredPolicy:
    return StoredPolicy(
        id=row.id,
        parent_id=row.parent_id,
        child_id=row.child_id,
        scope=row.scope,
        device_id=row.device_id,
        current_version=row.current_version,
        retired_at=row.retired_at,
        updated_at=row.updated_at,
    )


class SqlPolicyRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    # ------------------------------------------------------------------------- policies
    def create(
        self,
        *,
        policy_id: uuid.UUID,
        parent_id: uuid.UUID,
        child_id: uuid.UUID,
        scope: str,
        device_id: uuid.UUID | None,
        version_id: uuid.UUID,
        content: PolicyContent,
        created_by: uuid.UUID | None,
        now: dt.datetime,
    ) -> None:
        """A new child policy or device override at version 1."""
        self._session.add(
            PolicyRow(
                id=policy_id,
                parent_id=parent_id,
                child_id=child_id,
                scope=scope,
                device_id=device_id,
                current_version=1,
                retired_at=None,
                updated_at=now,
            )
        )
        self._session.flush()
        self._add_version(
            policy_id=policy_id,
            version=1,
            version_id=version_id,
            content=content,
            created_by=created_by,
            now=now,
        )

    def get(self, policy_id: uuid.UUID) -> StoredPolicy | None:
        row = self._session.get(PolicyRow, policy_id)
        return None if row is None else _policy(row)

    def active_child_policy(self, child_id: uuid.UUID) -> StoredPolicy | None:
        row = self._session.scalars(
            select(PolicyRow).where(
                PolicyRow.child_id == child_id,
                PolicyRow.scope == "CHILD",
                PolicyRow.retired_at.is_(None),
            )
        ).one_or_none()
        return None if row is None else _policy(row)

    def active_override(self, device_id: uuid.UUID) -> StoredPolicy | None:
        row = self._session.scalars(
            select(PolicyRow).where(
                PolicyRow.device_id == device_id,
                PolicyRow.scope == "DEVICE",
                PolicyRow.retired_at.is_(None),
            )
        ).one_or_none()
        return None if row is None else _policy(row)

    def current_version(self, policy_id: uuid.UUID) -> int:
        version: int = self._session.scalars(
            select(PolicyRow.current_version).where(PolicyRow.id == policy_id)
        ).one()
        return version

    def publish(
        self,
        *,
        policy_id: uuid.UUID,
        expected_version: int,
        version_id: uuid.UUID,
        content: PolicyContent,
        created_by: uuid.UUID | None,
        now: dt.datetime,
    ) -> int | None:
        """The new version number, or ``None`` when ``expected_version`` is not current (or the
        policy is retired): then nothing is written."""
        result = self._session.execute(
            update(PolicyRow)
            .where(
                PolicyRow.id == policy_id,
                PolicyRow.current_version == expected_version,
                PolicyRow.retired_at.is_(None),
            )
            .values(current_version=PolicyRow.current_version + 1, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:  # type: ignore[attr-defined]
            return None
        version = expected_version + 1
        self._add_version(
            policy_id=policy_id,
            version=version,
            version_id=version_id,
            content=content,
            created_by=created_by,
            now=now,
        )
        return version

    def retire(self, policy_id: uuid.UUID, now: dt.datetime) -> bool:
        """Retire an active override (its removal); False when it was not active."""
        result = self._session.execute(
            update(PolicyRow)
            .where(PolicyRow.id == policy_id, PolicyRow.retired_at.is_(None))
            .values(retired_at=now, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        return bool(result.rowcount == 1)  # type: ignore[attr-defined]

    # ------------------------------------------------------------------------- versions
    def version(self, policy_id: uuid.UUID, version: int) -> StoredVersion | None:
        row = self._session.scalars(
            select(PolicyVersionRow).where(
                PolicyVersionRow.policy_id == policy_id, PolicyVersionRow.version == version
            )
        ).one_or_none()
        return None if row is None else self._version(row)

    def versions(self, policy_id: uuid.UUID) -> list[StoredVersion]:
        rows = self._session.scalars(
            select(PolicyVersionRow)
            .where(PolicyVersionRow.policy_id == policy_id)
            .order_by(PolicyVersionRow.version)
        )
        return [self._version(row) for row in rows]

    def versions_page(
        self, policy_id: uuid.UUID, *, before: int | None, limit: int
    ) -> list[StoredVersion]:
        """Newest first: the versions below ``before`` (all when ``None``), at most ``limit``."""
        query = select(PolicyVersionRow).where(PolicyVersionRow.policy_id == policy_id)
        if before is not None:
            query = query.where(PolicyVersionRow.version < before)
        rows = self._session.scalars(query.order_by(PolicyVersionRow.version.desc()).limit(limit))
        return [self._version(row) for row in rows]

    def _version(self, row: PolicyVersionRow) -> StoredVersion:
        categories = dict(
            self._session.execute(
                select(
                    PolicyCategorySettingRow.category_code, PolicyCategorySettingRow.action
                ).where(PolicyCategorySettingRow.policy_version_id == row.id)
            ).all()
        )
        apps = self._session.scalars(
            select(PolicyAppRuleRow).where(PolicyAppRuleRow.policy_version_id == row.id)
        )
        domains = self._session.scalars(
            select(PolicyDomainRuleRow).where(PolicyDomainRuleRow.policy_version_id == row.id)
        )
        content = PolicyContent(
            quota=ScreenTimeQuota(row.weekday_quota_min, row.weekend_quota_min),
            schedule=WeeklySchedule(row.schedule_slots),
            safesearch_enabled=row.safesearch_enabled,
            categories=CategorySettings(categories),
            applications=tuple(AppRule(a.action, a.match_type, a.value, a.reason) for a in apps),
            domains=tuple(
                DomainRule(d.action, d.domain, d.include_subdomains, d.reason) for d in domains
            ),
        )
        return StoredVersion(
            id=row.id,
            policy_id=row.policy_id,
            version=row.version,
            content=content,
            content_hash=row.content_hash,
            created_by=row.created_by_user_id,
            created_at=row.created_at,
        )

    def _add_version(
        self,
        *,
        policy_id: uuid.UUID,
        version: int,
        version_id: uuid.UUID,
        content: PolicyContent,
        created_by: uuid.UUID | None,
        now: dt.datetime,
    ) -> None:
        self._session.add(
            PolicyVersionRow(
                id=version_id,
                policy_id=policy_id,
                version=version,
                weekday_quota_min=content.quota.weekday_min,
                weekend_quota_min=content.quota.weekend_min,
                schedule_slots=content.schedule.slots,
                safesearch_enabled=content.safesearch_enabled,
                content_hash=content_hash(content),
                created_by_user_id=created_by,
                created_at=now,
            )
        )
        self._session.flush()  # the rule rows reference the version
        self._session.add_all(
            [
                PolicyCategorySettingRow(
                    policy_version_id=version_id, category_code=code, action=action
                )
                for code, action in content.categories.actions.items()
            ]
        )
        self._session.add_all(
            [
                PolicyAppRuleRow(
                    id=uuid.uuid4(),
                    policy_version_id=version_id,
                    action=r.action,
                    match_type=r.match_type,
                    value=r.value,
                    reason=r.reason,
                )
                for r in content.applications
            ]
        )
        self._session.add_all(
            [
                PolicyDomainRuleRow(
                    id=uuid.uuid4(),
                    policy_version_id=version_id,
                    action=r.action,
                    domain=r.domain,
                    include_subdomains=r.include_subdomains,
                    reason=r.reason,
                )
                for r in content.domains
            ]
        )
        self._session.flush()
