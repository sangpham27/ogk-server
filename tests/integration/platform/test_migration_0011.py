"""Migration ``0011_blocked_app_requests`` (Contract Pack v1.10.0; assignment NT3).

On throwaway databases only (the VPS never downgrades; it rolls back by restoring a backup):

- from 0010 the upgrade rebuilds ``child_requests`` with an ``executable`` column (VARCHAR(128),
  nullable) and the CHECK ``ck_child_requests_executable``; every row keeps every value;
- the CHECKs accept ``BLOCKED_APP`` with an executable and refuse it without one, refuse an
  executable on the other types, and still refuse a domain on anything but ``BLOCKED_SITE``;
- the grant links of ``remote_commands`` survive the rebuild (dropping the old table would set
  them NULL); ``foreign_key_check`` and ``integrity_check`` are clean; the five indexes keep
  their names;
- the downgrade restores the 0010 table when no ``BLOCKED_APP`` request exists and refuses,
  changing nothing, while one does.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from tests._support.db import downgrade, migrate
from tests.integration.platform.test_migration_0003 import connect, revision
from tests.integration.platform.test_migration_0009 import (
    at_0007,
    at_0008,
    at_0009,
    cipher,
    columns_of,
)
from tests.integration.platform.test_migration_0010 import (
    REQUEST_COLUMNS,
    decided,
    grant_for,
    insert_request,
    links,
)

__all__ = ["at_0007", "at_0008", "at_0009", "cipher"]  # fixtures shared with earlier tests

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-063")]

INDEXES = {
    "uq_child_requests_device_id_idempotency_key",
    "ix_child_requests_child_id_created_at",
    "ix_child_requests_parent_id_status_created_at",
    "ix_child_requests_pending_cap",
    "ix_child_requests_pending",
}


@pytest.fixture
def at_0010(at_0009: Path) -> Path:
    migrate(at_0009, "0010")
    return at_0009


def index_names(path: Path) -> set[str]:
    with connect(path) as db:
        query = "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='child_requests'"
        return {r[0] for r in db.execute(query) if not r[0].startswith("sqlite_autoindex")}


def clean(path: Path) -> None:
    with connect(path) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_the_upgrade_adds_executable_and_keeps_rows_and_grant_links(at_0010: Path) -> None:
    pending = insert_request(at_0010)
    approved = insert_request(at_0010, **decided("APPROVED"))
    site = insert_request(at_0010, type="BLOCKED_SITE", domain="youtube.com")
    grant_for(at_0010, approved)
    migrate(at_0010, "0011")
    assert revision(at_0010) == "0011"
    assert columns_of(at_0010, "child_requests") == {
        **REQUEST_COLUMNS, "executable": ("VARCHAR(128)", False),
    }  # fmt: skip
    assert links(at_0010) == [approved]
    with connect(at_0010) as db:
        rows = dict(db.execute("SELECT id, type FROM child_requests").fetchall())
    assert rows == {pending: "ADDITIONAL_TIME", approved: "ADDITIONAL_TIME", site: "BLOCKED_SITE"}
    assert index_names(at_0010) == INDEXES
    clean(at_0010)


def test_a_blocked_app_request_is_accepted(at_0010: Path) -> None:
    migrate(at_0010, "0011")
    insert_request(at_0010, type="BLOCKED_APP", executable="scratch.exe")


@pytest.mark.parametrize(
    "overrides",
    [
        {"type": "BLOCKED_APP"},
        {"type": "BLOCKED_APP", "executable": "a.exe", "domain": "youtube.com"},
        {"type": "ADDITIONAL_TIME", "executable": "a.exe"},
        {"type": "BLOCKED_SITE", "domain": "youtube.com", "executable": "a.exe"},
        {"type": "BLOCKED_APP", "executable": ""},
        {"type": "BLOCKED_APP", "executable": "a" * 126 + ".exe"},
        {"type": "LOCK"},
    ],
)
def test_the_checks_refuse_what_the_model_forbids(at_0010: Path, overrides: dict[str, Any]) -> None:
    migrate(at_0010, "0011")
    with pytest.raises(sqlite3.IntegrityError):
        insert_request(at_0010, **overrides)


def test_the_downgrade_restores_0010_and_keeps_links(at_0010: Path) -> None:
    approved = insert_request(at_0010, **decided("APPROVED"))
    grant_for(at_0010, approved)
    migrate(at_0010, "0011")
    downgrade(at_0010, "0010")
    assert revision(at_0010) == "0010"
    assert columns_of(at_0010, "child_requests") == REQUEST_COLUMNS
    assert links(at_0010) == [approved]
    assert index_names(at_0010) == INDEXES
    clean(at_0010)


def test_the_downgrade_refuses_while_a_blocked_app_request_exists(at_0010: Path) -> None:
    migrate(at_0010, "0011")
    insert_request(at_0010, type="BLOCKED_APP", executable="scratch.exe")
    with pytest.raises(Exception, match="BLOCKED_APP"):
        downgrade(at_0010, "0010")
    assert revision(at_0010) == "0011"
