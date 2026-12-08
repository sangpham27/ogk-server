"""Policy integration tests reuse the device API fixtures (a household with a child)."""

from __future__ import annotations

from tests.api.devices.conftest import admin, db, home, neighbour

__all__ = ["admin", "db", "home", "neighbour"]
