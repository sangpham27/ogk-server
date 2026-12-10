"""The permanently exempted resources at the current exemption revision (FR-038; R-19)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ogk.modules.classification.public import read_system_revisions
from ogk.modules.policies.domain.exemptions import ExemptedResource, ExemptionSet
from ogk.modules.policies.infrastructure.models import ExemptedResourceRow


class SqlExemptionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def current(self) -> ExemptionSet:
        rows = self._session.scalars(select(ExemptedResourceRow))
        return ExemptionSet(
            revision=read_system_revisions(self._session).exemptions,
            items=tuple(
                ExemptedResource(r.kind, r.value, r.include_subdomains, r.purpose, r.label, id=r.id)
                for r in rows
            ),
        )
