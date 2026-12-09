"""Two parents' editors publish on the same version at once: one 201, one 409 (task T104).

FR-041, SC-007; R-46. Each thread has its own client; both send ``expected_version = 1``. The
publish is the conditional ``UPDATE ... WHERE current_version = :expected`` under ``BEGIN
IMMEDIATE``, so exactly one commits version 2 with its audit record and the other answers
``409 VERSION_CONFLICT`` with ``current_version = 2`` and writes nothing.
"""

from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import bootstrap_admin, sign_in
from tests.api.devices.conftest import new_household
from tests.api.policies.conftest import content, publish

pytestmark = [pytest.mark.concurrency, pytest.mark.req("FR-041", "SC-007")]
THREADS = 2


def test_two_publishes_on_one_version_give_one_201_and_one_409(
    business_app: Any, bclient: TestClient, migrated_db: Path
) -> None:
    account = bootstrap_admin(business_app)
    admin = sign_in(business_app, account.email, account.password)
    home = new_household(business_app, bclient, admin, "race@example.test")
    start = threading.Barrier(THREADS)

    def attempt(minutes: int) -> tuple[int, str, Any]:
        client = TestClient(business_app, base_url="https://testserver")
        start.wait()
        response = publish(client, home, 1, content(weekday_quota_min=minutes))
        body = response.json()
        error = body.get("error", {})
        context = (error.get("details") or [{}])[0].get("context")
        return response.status_code, error.get("code", ""), context

    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        results = sorted(pool.map(attempt, (61, 62)))
    assert results == [(201, "", None), (409, "VERSION_CONFLICT", {"current_version": 2})]
    with sqlite3.connect(migrated_db) as db:
        published = db.execute(
            "SELECT count(*) FROM policy_audit_records WHERE action = 'POLICY_PUBLISHED'"
        ).fetchone()[0]
        assert published == 1
        assert db.execute("SELECT max(version) FROM policy_versions").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM policy_versions").fetchone()[0] == 2
