"""Category list and domain lookup (tasks T134; FR-033, FR-035; ``listCategories``,
``lookupClassification``).

Read-only units of work. The lookup accepts any normalised hostname and answers for its
registrable domain, as enforcement does (a dataset domain covers its subdomains, Contract Pack
v1.3.9): ``m.youtube.com`` gets ``youtube.com`` and its category. A malformed host, an IP literal
or a bare public suffix is 422 ``VALIDATION_FAILED`` (``domain``, ``INVALID_HOSTNAME``); a domain
without a row, an unknown suffix included, is ``UNCLASSIFIED`` without ``updated_at``.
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
        checked = RegistrableDomain.of_host(domain, self._ctx.suffixes).value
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
