"""Reading the dataset (tasks T134; data-model.md §3.5; R-50, R-52).

Everything runs in the caller's session, so a snapshot and the policy rows it is compiled with
come from one transaction.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ogk.modules.classification.domain.categories import (
    CLASSIFIED,
    UNCLASSIFIED,
    ClassificationSnapshot,
    DomainCategory,
    StoredClassification,
)
from ogk.modules.classification.infrastructure.models import (
    DomainCategoryRow,
    DomainClassificationRow,
    SystemRevisionRow,
)


class SqlClassificationReader:
    def __init__(self, session: Session) -> None:
        self._session = session

    def snapshot(self) -> ClassificationSnapshot:
        revision = self._session.scalar(
            select(SystemRevisionRow.revision).where(SystemRevisionRow.name == "classification")
        )
        found: dict[str, list[str]] = {code: [] for code in CLASSIFIED}
        rows = self._session.execute(
            select(DomainClassificationRow.category_code, DomainClassificationRow.domain).order_by(
                DomainClassificationRow.domain
            )
        )
        for code, domain in rows:
            found[code].append(domain)
        return ClassificationSnapshot(
            revision=int(revision or 0), domains={c: tuple(d) for c, d in found.items()}
        )

    def categories(self) -> list[DomainCategory]:
        labels = dict(
            self._session.execute(select(DomainCategoryRow.code, DomainCategoryRow.label)).all()
        )
        counts = dict(
            self._session.execute(
                select(DomainClassificationRow.category_code, func.count()).group_by(
                    DomainClassificationRow.category_code
                )
            ).all()
        )
        return [
            DomainCategory(code=code, label=labels[code], classified_domains=counts.get(code, 0))
            for code in (*CLASSIFIED, UNCLASSIFIED)
        ]

    def lookup(self, domain: str) -> StoredClassification | None:
        row = self._session.get(DomainClassificationRow, domain)
        return None if row is None else StoredClassification(row.category_code, row.updated_at)
