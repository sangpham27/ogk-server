"""Report API test fixtures: re-export device fixtures for the reporting subdirectory."""

from __future__ import annotations

from tests.api.conftest import contract
from tests.api.devices.conftest import admin, db, home, neighbour

__all__ = ["admin", "contract", "db", "home", "neighbour"]
