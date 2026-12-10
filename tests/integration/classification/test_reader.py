"""The classification snapshot read by the policy compiler (task T129; FR-035; R-50, R-52).

``read_classification(session)`` returns, in the caller's transaction, the ``classification``
system revision and each classified category's domains in ascending order; every classified
category is present (an empty tuple when it has none), and ``UNCLASSIFIED`` never is.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from sqlalchemy import text

from ogk.modules.classification.infrastructure.models import DomainClassificationRow
from ogk.modules.classification.public import read_classification
from ogk.platform.db.uow import UnitOfWork

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-035")]

CLASSIFIED = ("EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE")
AT = dt.datetime(2026, 12, 10, 8, 0, tzinfo=dt.UTC)


def snapshot(uow: UnitOfWork) -> Any:
    return read_classification(uow.session)


def add(uow: UnitOfWork, domain: str, category: str) -> None:
    uow.session.add(DomainClassificationRow(domain=domain, category_code=category, updated_at=AT))
    uow.session.flush()


def test_the_snapshot_maps_each_classified_category_to_its_sorted_domains(app: Any) -> None:
    def check(uow: UnitOfWork) -> None:
        before = snapshot(uow)
        assert tuple(before.domains) == CLASSIFIED
        add(uow, "example.org", "GAMING")
        add(uow, "example.com", "GAMING")
        add(uow, "example.net", "EDUCATION")
        # Read in the same, still uncommitted transaction: the caller's view, not a new one.
        after = snapshot(uow)
        gaming = sorted({*before.domains["GAMING"], "example.com", "example.org"})
        assert after.domains["GAMING"] == tuple(gaming)
        assert "example.net" in after.domains["EDUCATION"]
        assert all(list(d) == sorted(d) for d in after.domains.values())
        assert "UNCLASSIFIED" not in after.domains

    app.state.container.uow.run(check)


def test_the_snapshot_carries_the_classification_revision(app: Any) -> None:
    def check(uow: UnitOfWork) -> None:
        uow.session.execute(
            text("UPDATE system_revisions SET revision = 7 WHERE name = 'classification'")
        )
        assert snapshot(uow).revision == 7

    app.state.container.uow.run(check)
