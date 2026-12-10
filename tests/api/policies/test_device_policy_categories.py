"""Category expansion in the delivered document (task T339; US4.12; FR-105, FR-106; R-52).

Every category's ``domains[]`` comes from the dataset in force at the document's
``classification_revision``, read in the fetch's transaction: allowed and blocked categories
alike, sorted by code point, ``UNCLASSIFIED`` always empty. One revision is compiled once: a
repeated ``GET /device/policy`` compiles nothing more and keeps the same bytes and ``issued_at``.
"""

from __future__ import annotations

import base64
import json
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.policies.domain.effective import EffectivePolicyCompiler
from tests.acceptance.test_q05_q07_policies import Agent, apply, enroll_agent, fetch, fingerprint
from tests.api.devices.conftest import Household, db, home

__all__ = ["db", "home"]

pytestmark = [pytest.mark.api, pytest.mark.req("FR-105", "FR-106")]

CLASSIFIED = ("EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE")


def dataset(db: sqlite3.Connection) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {code: [] for code in CLASSIFIED}
    for domain, code in db.execute(
        "SELECT domain, category_code FROM domain_classifications ORDER BY domain"
    ):
        found[code].append(domain)
    return found


@pytest.fixture
def agent(bclient: TestClient, home: Household) -> Agent:
    return enroll_agent(bclient, home, fingerprint())


def test_every_category_lists_the_dataset_in_force(
    bclient: TestClient, agent: Agent, db: sqlite3.Connection
) -> None:
    document = apply(bclient, agent)
    (revision,) = db.execute(
        "SELECT revision FROM system_revisions WHERE name = 'classification'"
    ).fetchone()
    assert document["classification_revision"] == revision == 1
    expected = dataset(db)
    assert all(len(expected[code]) >= 20 for code in CLASSIFIED)
    for code in CLASSIFIED:
        listed = document["categories"][code]["domains"]
        assert listed == sorted(expected[code]), code  # code point order
    assert document["categories"]["UNCLASSIFIED"]["domains"] == []
    actions = {c["action"] for c in document["categories"].values()}
    assert actions == {"ALLOW", "BLOCK"}  # the default profile: both actions listed alike


def test_one_revision_is_compiled_once(
    bclient: TestClient, agent: Agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    original = EffectivePolicyCompiler.canonical

    def counting(self: EffectivePolicyCompiler, inputs: Any) -> bytes:
        calls.append(inputs.effective_revision)
        return original(self, inputs)

    monkeypatch.setattr(EffectivePolicyCompiler, "canonical", counting)
    first = fetch(bclient, agent)
    assert first.status_code == 200, first.text
    assert len(calls) == 1
    for _ in range(3):
        again = fetch(bclient, agent)
        assert again.status_code == 200
        assert again.content == first.content  # same bytes, same issued_at
    assert len(calls) == 1
    served = json.loads(base64.b64decode(first.json()["document"]))
    assert sum(served["categories"][c]["domains"] != [] for c in CLASSIFIED) == 5
