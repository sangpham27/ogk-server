"""Public interface of the ``classification`` module.

Other modules may import only this module (research R-05, R-33). ``registrable_domain`` is the
host normalisation a child's website report reuses (US10, Contract Pack v1.8.0).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from ogk.modules.classification.domain.categories import ClassificationSnapshot
from ogk.modules.classification.domain.registrable import RegistrableDomain
from ogk.modules.classification.infrastructure.reader import SqlClassificationReader
from ogk.modules.classification.infrastructure.revisions import SystemRevisions
from ogk.modules.classification.infrastructure.revisions import (
    read_system_revisions as _read_system_revisions,
)
from ogk.modules.classification.infrastructure.suffix_list import BundledSuffixList

__all__ = [
    "ClassificationSnapshot",
    "SystemRevisions",
    "read_classification",
    "read_system_revisions",
    "registrable_domain",
]


def read_system_revisions(session: Session) -> SystemRevisions:
    """The current dataset and exemption revisions, read in the caller's transaction."""
    return _read_system_revisions(session)


def read_classification(session: Session) -> ClassificationSnapshot:
    """The dataset revision and each classified category's sorted domains, read in the caller's
    transaction (the policy compiler's input, R-52)."""
    return SqlClassificationReader(session).snapshot()


_SUFFIXES = BundledSuffixList()


def registrable_domain(host: str) -> str:
    """The host's registrable domain (eTLD+1, the bundled offline public suffix list), as
    ``lookupClassification`` reduces it; 422 ``domain`` ``INVALID_HOSTNAME`` for a value that is not
    a normalised hostname, an IP literal or a bare public suffix."""
    return RegistrableDomain.of_host(host, _SUFFIXES).value
