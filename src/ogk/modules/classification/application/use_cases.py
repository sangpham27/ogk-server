"""Category list and domain lookup (tasks T134; FR-033, FR-035; ``listCategories``,
``lookupClassification``).

Read-only units of work. The lookup checks the domain first (422 ``VALIDATION_FAILED``, field
``domain``) and answers ``UNCLASSIFIED`` without ``updated_at`` when the dataset has no row.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ogk.modules.classification.domain.categories import (
    UNCLASSIFIED,
    DomainCategory,
    StoredClassification,
)
from ogk.modules.classification.domain.registrable import RegistrableDomain, SuffixList
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory


class ClassificationReader(Protocol):
    def categories(self) -> list[DomainCategory]: ...

    def lookup(self, domain: str) -> StoredClassification | None: ...


@dataclass(frozen=True)
class ClassificationContext:
    uow: UnitOfWorkFactory
    reader: Callable[[UnitOfWork], ClassificationReader]
    suffixes: SuffixList


@dataclass(frozen=True, slots=True)
class Classification:
    domain: str
    category: str
    updated_at: dt.datetime | None


class ListCategories:
    def __init__(self, ctx: ClassificationContext) -> None:
        self._ctx = ctx

    def execute(self) -> list[DomainCategory]:
        return self._ctx.uow.run(lambda u: self._ctx.reader(u).categories(), write=False)


class LookupClassification:
    def __init__(self, ctx: ClassificationContext) -> None:
        self._ctx = ctx

    def execute(self, domain: str) -> Classification:
        checked = RegistrableDomain.parse(domain, self._ctx.suffixes).value
        found = self._ctx.uow.run(lambda u: self._ctx.reader(u).lookup(checked), write=False)
        if found is None:
            return Classification(checked, UNCLASSIFIED, None)
        return Classification(checked, found.category, found.updated_at)


@dataclass
class ClassificationServices:
    ctx: ClassificationContext

    def __post_init__(self) -> None:
        self.list_categories = ListCategories(self.ctx)
        self.lookup = LookupClassification(self.ctx)
