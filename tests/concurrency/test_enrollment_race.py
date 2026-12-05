"""Ten agents race to use one pairing code: exactly one enrolls (tasks T082; FR-018, SC-002).

Each thread has its own client and its own computer (fingerprint). The code is consumed with a
conditional update inside the enrollment transaction, so every other attempt sees a used code and
gets the uniform 400 PAIRING_CODE_INVALID.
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
from tests.api.devices.conftest import enroll, new_code, new_household

pytestmark = [pytest.mark.concurrency, pytest.mark.req("FR-018", "SC-002")]
THREADS = 10


def test_ten_threads_one_code_one_device(
    business_app: Any, bclient: TestClient, migrated_db: Path
) -> None:
    account = bootstrap_admin(business_app)
    admin = sign_in(business_app, account.email, account.password)
    home = new_household(business_app, bclient, admin, "race@example.test")
    code = new_code(bclient, home)
    start = threading.Barrier(THREADS)

    def attempt(n: int) -> tuple[int, str]:
        client = TestClient(business_app, base_url="https://testserver")
        start.wait()
        response = enroll(client, code, fingerprint=f"fp-race-computer-{n:04d}")
        body = response.json()
        return response.status_code, body.get("error", {}).get("code", "")

    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        results = sorted(pool.map(attempt, range(THREADS)))
    assert results == [(201, "")] + [(400, "PAIRING_CODE_INVALID")] * (THREADS - 1)
    with sqlite3.connect(migrated_db) as db:
        assert db.execute("SELECT count(*) FROM devices").fetchone()[0] == 1
        consumed = db.execute(
            "SELECT count(*) FROM enrollment_codes WHERE consumed_at IS NOT NULL"
        ).fetchone()[0]
        assert consumed == 1
        assert db.execute("SELECT count(*) FROM device_credentials").fetchone()[0] == 2
