"""The six website categories (spec FR-033; data-model.md §3.5 ``domain_categories``).

Five are classified by the dataset; ``UNCLASSIFIED`` is every domain without a row.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass

CLASSIFIED = ("EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE")
UNCLASSIFIED = "UNCLASSIFIED"
CATEGORY_CODES = (*CLASSIFIED, UNCLASSIFIED)


@dataclass(frozen=True, slots=True)
class DomainCategory:
    """A category with its label and the number of dataset domains in it."""

    code: str
    label: str
    classified_domains: int


@dataclass(frozen=True, slots=True)
class StoredClassification:
    """A dataset row: the domain's category and when it was set."""

    category: str
    updated_at: dt.datetime


@dataclass(frozen=True, slots=True)
class ClassificationSnapshot:
    """The ``classification`` revision and each classified category's domains, ascending."""

    revision: int
    domains: Mapping[str, tuple[str, ...]]
