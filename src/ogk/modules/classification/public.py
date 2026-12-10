"""Public interface of the ``classification`` module.

Other modules may import only this module (research R-05, R-33).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from ogk.modules.classification.domain.categories import ClassificationSnapshot
from ogk.modules.classification.infrastructure.reader import SqlClassificationReader
from ogk.modules.classification.infrastructure.revisions import SystemRevisions
from ogk.modules.classification.infrastructure.revisions import (
    read_system_revisions as _read_system_revisions,
)

__all__ = [
    "ClassificationSnapshot",
    "SystemRevisions",
    "read_classification",
    "read_system_revisions",
]


def read_system_revisions(session: Session) -> SystemRevisions:
    """The current dataset and exemption revisions, read in the caller's transaction."""
    return _read_system_revisions(session)


def read_classification(session: Session) -> ClassificationSnapshot:
    """The dataset revision and each classified category's sorted domains, read in the caller's
    transaction (the policy compiler's input, R-52)."""
    return SqlClassificationReader(session).snapshot()
