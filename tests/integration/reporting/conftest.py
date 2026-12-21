"""Golden-report integration fixtures: reuse the device/household fixtures."""

from __future__ import annotations

from tests.api.conftest import contract
from tests.api.devices.conftest import admin, db, home, neighbour

__all__ = ["admin", "contract", "db", "home", "neighbour"]
