"""Health endpoints (T046; FR-086)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.main import create_app
from ogk.platform.config import Settings
from ogk.platform.db import migrate as migrate_module

pytestmark = [pytest.mark.api, pytest.mark.req("FR-086")]


@pytest.fixture
def client(settings: Settings, migrated_db: object) -> Iterator[TestClient]:
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        yield c


def test_live_returns_only_status(client: TestClient, contract: Any) -> None:
    r = client.get("/api/v1/health/live")
    assert contract.assert_matches(r, "HealthStatus", status=200) == {"status": "ok"}


def test_ready_checks_database_and_migrations(client: TestClient) -> None:
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_ready_reports_unavailable_without_details_when_db_is_not_migrated(
    settings: Settings,
) -> None:
    # No migrated_db fixture: the database file is empty, so the head revision does not match.
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        r = c.get("/api/v1/health/ready")
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable"}


def test_unknown_route_follows_error_contract(client: TestClient, contract: Any) -> None:
    contract.assert_error(client.get("/api/v1/does-not-exist"), 404, "NOT_FOUND")


def test_ready_is_unavailable_not_an_error_when_migrations_cannot_be_located(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(migrate_module, "candidate_directories", lambda: [tmp_path / "missing"])
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable"}
