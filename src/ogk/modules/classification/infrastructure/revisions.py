"""The two system revision counters (data-model.md §3.5 ``system_revisions``)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ogk.modules.classification.infrastructure.models import SystemRevisionRow


@dataclass(frozen=True, slots=True)
class SystemRevisions:
    """Inputs of every compiled policy document: the dataset and the exemption set revisions."""

    classification: int
    exemptions: int


def read_system_revisions(session: Session) -> SystemRevisions:
    values = dict(session.execute(select(SystemRevisionRow.name, SystemRevisionRow.revision)).all())
    return SystemRevisions(classification=values["classification"], exemptions=values["exemptions"])
