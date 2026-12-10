"""``GET /domain-categories`` and ``GET /domain-classifications/{domain}`` (task T129).

- ``listCategories`` (PARENT and ADMIN): the six categories in contract order, each with its
  label and the number of classified domains in the dataset; ``UNCLASSIFIED`` counts 0 because
  absence means unclassified (FR-033, FR-035).
- ``lookupClassification`` (PARENT): any normalised hostname, answered for its registrable domain
  as enforcement does (a dataset domain covers its subdomains, Contract Pack v1.3.9): the
  ``domain`` field is that registrable domain, with its category, or ``UNCLASSIFIED`` without
  ``updated_at`` when it has no row (an unknown suffix included). A malformed host, an IP literal
  or a bare public suffix is 422 ``VALIDATION_FAILED``, ``domain``, ``INVALID_HOSTNAME``
  (Contract Pack v1.4.0).

The rows are inserted here on top of migration head with IANA-reserved names, so the counts do
not depend on the shipped dataset.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.db.types import ISO_FORMAT
from tests._support.accounts import API, Session
from tests.api.conftest import schema_errors
from tests.api.devices.conftest import Household, admin, db, home

__all__ = ["admin", "db", "home"]

pytestmark = [pytest.mark.api, pytest.mark.req("FR-033", "FR-035")]

ORDER = ["EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE"]
ADDED = {"example.com": "GAMING", "example.net": "GAMING", "example.org": "EDUCATION"}
AT = dt.datetime(2026, 12, 10, 8, 0, tzinfo=dt.UTC)


@pytest.fixture
def classified(db: sqlite3.Connection) -> dict[str, int]:
    """The counts before the test rows, then the rows themselves."""
    # youtube.com is in the shipped dataset from migration 0006; before it, add it here.
    db.execute(
        "INSERT OR IGNORE INTO domain_classifications (domain, category_code, updated_at)"
        " VALUES ('youtube.com', 'ENTERTAINMENT', ?)",
        (AT.strftime(ISO_FORMAT),),
    )
    before = dict(
        db.execute(
            "SELECT category_code, COUNT(*) FROM domain_classifications GROUP BY category_code"
        ).fetchall()
    )
    db.executemany(
        "INSERT INTO domain_classifications (domain, category_code, updated_at) VALUES (?, ?, ?)",
        [(d, c, AT.strftime(ISO_FORMAT)) for d, c in ADDED.items()],
    )
    return before


@pytest.mark.parametrize("who", ["parent", "admin"])
def test_the_six_categories_come_with_their_dataset_counts(
    bclient: TestClient,
    home: Household,
    admin: Session,
    classified: dict[str, int],
    who: str,
) -> None:
    session = home.session if who == "parent" else admin
    response = bclient.get(f"{API}/domain-categories", headers=session.headers())
    assert response.status_code == 200, response.text
    body = response.json()
    assert [schema_errors(item, "Category") for item in body] == [[]] * len(body)
    assert [c["code"] for c in body] == [*ORDER, "UNCLASSIFIED"]
    counts = {c["code"]: c["classified_domains"] for c in body}
    expected = {code: classified.get(code, 0) for code in ORDER}
    expected["GAMING"] += 2
    expected["EDUCATION"] += 1
    assert counts == {**expected, "UNCLASSIFIED": 0}
    labels = {c["code"]: c["label"] for c in body}
    assert labels["SOCIAL_NETWORKING"] == "Social networking"
    assert labels["AGE_INAPPROPRIATE"] == "Age-inappropriate"


def test_a_classified_domain_is_looked_up_with_its_category(
    bclient: TestClient, contract: Any, home: Household, classified: dict[str, int]
) -> None:
    del classified
    response = bclient.get(
        f"{API}/domain-classifications/example.org", headers=home.session.headers()
    )
    body = contract.assert_matches(response, "Classification", 200)
    assert body == {
        "domain": "example.org",
        "category": "EDUCATION",
        "updated_at": "2026-12-10T08:00:00.000Z",
    }


def test_a_domain_without_a_row_is_unclassified(
    bclient: TestClient, contract: Any, home: Household
) -> None:
    response = bclient.get(
        f"{API}/domain-classifications/unlisted-example.co.uk", headers=home.session.headers()
    )
    body = contract.assert_matches(response, "Classification", 200)
    assert body == {"domain": "unlisted-example.co.uk", "category": "UNCLASSIFIED"}


def lookup(client: TestClient, home: Household, host: str) -> Any:
    return client.get(f"{API}/domain-classifications/{host}", headers=home.session.headers())


@pytest.mark.parametrize(
    ("host", "registrable"), [("m.youtube.com", "youtube.com"), ("www.example.org", "example.org")]
)
def test_a_subdomain_gets_the_category_of_its_registrable_domain(
    *,
    bclient: TestClient,
    contract: Any,
    home: Household,
    classified: dict[str, int],
    host: str,
    registrable: str,
) -> None:
    """Enforcement lets a dataset domain cover its subdomains, so the lookup does too."""
    del classified
    direct = contract.assert_matches(lookup(bclient, home, registrable), "Classification", 200)
    via_subdomain = contract.assert_matches(lookup(bclient, home, host), "Classification", 200)
    assert via_subdomain == direct
    assert via_subdomain["domain"] == registrable
    assert via_subdomain["category"] != "UNCLASSIFIED"


def test_a_host_under_an_unknown_suffix_is_unclassified_not_an_error(
    bclient: TestClient, contract: Any, home: Household
) -> None:
    body = contract.assert_matches(
        lookup(bclient, home, "www.example.notatld"), "Classification", 200
    )
    assert body == {"domain": "www.example.notatld", "category": "UNCLASSIFIED"}


@pytest.mark.parametrize("host", ["Example.com", "1.2.3.44", "example.com:443", "co.uk", "com.vn"])
def test_a_malformed_host_an_ip_literal_or_a_bare_suffix_is_422(
    bclient: TestClient, contract: Any, home: Household, host: str
) -> None:
    error = contract.assert_error(lookup(bclient, home, host), 422, "VALIDATION_FAILED")
    assert error["details"] == [{"field": "domain", "issue": "INVALID_HOSTNAME"}]


def test_the_lookup_is_for_parents_only(bclient: TestClient, contract: Any, admin: Session) -> None:
    response = bclient.get(f"{API}/domain-classifications/example.com", headers=admin.headers())
    contract.assert_error(response, 403, "ROLE_NOT_PERMITTED")
