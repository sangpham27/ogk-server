"""Shared set-up for the child-request integration tests: the device API fixtures."""

from __future__ import annotations

from tests.api.devices.conftest import admin, db, home, neighbour

__all__ = ["admin", "db", "home", "neighbour"]
