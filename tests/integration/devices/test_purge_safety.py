"""Purge safety: no table can lose rows to the device purge unseen (FR-021a; data-model.md §3.3).

``purge_removed_devices`` must never let the foreign-key cascade delete data early. So every
table with a foreign key to ``devices`` must be either:

- handled by the purge itself (``purge.HANDLED_BY_PURGE``, each with the reason), or
- declared in ``tables`` by a ``DeviceReferenceChecker`` (the purge waits for its rows) or a
  ``DeviceDataEraser`` (the purge deletes its rows explicitly, R-68) bound in
  ``bootstrap.PORT_BINDINGS``.

A story that adds such a table must bind its checker or eraser in the same change, or this test
fails.
"""

from __future__ import annotations

import contextlib
import shutil
import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import cast

import pytest

from ogk.bootstrap import PORT_BINDINGS
from ogk.modules.devices.application.ports import DeviceDataEraser, DeviceReferenceChecker
from ogk.modules.devices.application.purge import HANDLED_BY_PURGE

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-021a")]


def referencing_devices(db: sqlite3.Connection) -> set[str]:
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {
        table
        for table in tables
        for fk in db.execute(f"PRAGMA foreign_key_list('{table}')")
        if fk[2] == "devices"
    }


def unguarded(db: sqlite3.Connection, checkers: Iterable[DeviceReferenceChecker]) -> list[str]:
    declared = {table for checker in checkers for table in checker.tables}
    return sorted(referencing_devices(db) - set(HANDLED_BY_PURGE) - declared)


def bound_checkers() -> tuple[DeviceReferenceChecker, ...]:
    """The bound checkers and erasers: both declare the tables they answer for."""
    checkers = cast(tuple[DeviceReferenceChecker, ...], PORT_BINDINGS[DeviceReferenceChecker])
    erasers = cast(tuple[DeviceReferenceChecker, ...], PORT_BINDINGS[DeviceDataEraser])
    return (*checkers, *erasers)


def test_every_table_referencing_devices_is_guarded(migrated_db: Path) -> None:
    with contextlib.closing(sqlite3.connect(migrated_db)) as db:
        assert unguarded(db, bound_checkers()) == []


def test_every_handled_table_really_references_devices(migrated_db: Path) -> None:
    """No stale entry hides a table that was renamed or dropped."""
    with contextlib.closing(sqlite3.connect(migrated_db)) as db:
        assert set(HANDLED_BY_PURGE) <= referencing_devices(db)
    assert all(reason.strip() for reason in HANDLED_BY_PURGE.values())


def test_a_new_referencing_table_without_a_checker_fails(migrated_db: Path, tmp_path: Path) -> None:
    copy = tmp_path / "copy.db"
    shutil.copyfile(migrated_db, copy)
    with contextlib.closing(sqlite3.connect(copy)) as db:
        db.execute(
            "CREATE TABLE future_device_records (id TEXT PRIMARY KEY,"
            " device_id TEXT REFERENCES devices (id) ON DELETE CASCADE)"
        )
        assert unguarded(db, bound_checkers()) == ["future_device_records"]

        class FutureChecker:
            tables = ("future_device_records",)

            def has_references(self, uow: object, device_id: object) -> bool:
                return False

        checker = cast(DeviceReferenceChecker, FutureChecker())
        assert unguarded(db, (*bound_checkers(), checker)) == []
