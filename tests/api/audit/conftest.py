"""Shared set-up for the audit API tests: two households, each with a child."""

from __future__ import annotations

from tests.api.devices.conftest import admin, db, home, neighbour

__all__ = ["admin", "db", "home", "neighbour"]
