"""Test applications are free of background races (test hygiene, 2026-12-08).

- The scheduler: the application's lifespan starts every registered background job, and each job
  runs once at start on a worker thread. A test that moves the fake clock forward could then race
  a late first run (the device-cleanup job deleted credentials a test still expected). The test
  applications are built with ``start_jobs=False``; job tests call the job directly. The default
  stays on, so ``ogk serve`` still runs its jobs.
- Migrations: the Alembic environment disposes its engine even when a migration refuses (a
  downgrade that would lose data). A pooled SQLite connection left to the garbage collector holds
  the ``-wal`` file open on Windows, and removing it then fails at random.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import sqlalchemy
from alembic.runtime.migration import MigrationContext
from fastapi.testclient import TestClient

from ogk.platform.config import Settings
from tests._support.db import downgrade, migrate

pytestmark = [pytest.mark.integration]


def test_the_business_test_app_starts_no_background_job(bclient: TestClient) -> None:
    jobs = bclient.app.state.container.jobs  # type: ignore[attr-defined]
    assert jobs.names  # jobs are registered ...
    assert jobs.running is False  # ... but the test application does not run them


def test_the_platform_test_app_starts_no_background_job(client: TestClient) -> None:
    assert client.app.state.container.jobs.running is False  # type: ignore[attr-defined]


def test_the_application_starts_its_jobs_by_default(settings: Settings, migrated_db: Path) -> None:
    from ogk.main import create_app  # noqa: PLC0415 - import after settings exist

    app: Any = create_app(settings)
    with TestClient(app, base_url="https://testserver"):
        assert app.state.container.jobs.running is True
    assert app.state.container.jobs.running is False


def test_a_refused_migration_still_disposes_its_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "ogk.sqlite3"
    migrate(path, "0003")
    disposed: list[str] = []
    real = sqlalchemy.engine.Engine.dispose

    def spy(self: sqlalchemy.engine.Engine, close: bool = True) -> None:
        disposed.append(str(self.url))
        real(self, close)

    def refuse(*_: Any, **__: Any) -> None:
        raise RuntimeError("refused")  # as a downgrade that would lose data does

    monkeypatch.setattr(sqlalchemy.engine.Engine, "dispose", spy)
    monkeypatch.setattr(MigrationContext, "run_migrations", refuse)
    with pytest.raises(RuntimeError, match="refused"):
        downgrade(path, "0002")
    assert len(disposed) == 1
