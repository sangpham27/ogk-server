"""Quickstart Q5b as a user journey (task T098; US3.2, SC-017).

Moved unchanged from test_q05_q07_policies.py when T311 (the default-policy backfill, the last
step of migration 0005) turned it green; the other Q5-Q7 journeys stay red until group (j).
"""

from __future__ import annotations

import contextlib
import shutil
import sqlite3
import uuid
from pathlib import Path

import pytest

from ogk.platform.config import Settings
from tests._support.db import migrate

pytestmark = pytest.mark.req("FR-090")


@pytest.mark.req("SC-017")
def test_q5b_backfill_gives_every_live_child_one_system_v1(
    tmp_path: Path, settings: Settings
) -> None:
    """US3.2 / SC-017: a 0004 database with children upgrades to one v1 each, twice."""
    path = settings.database_file
    path.parent.mkdir(parents=True, exist_ok=True)
    migrate(path, "0004")
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
        parent_id, now = str(uuid.uuid4()), "2026-12-01T09:00:00.000000Z"
        db.execute(
            "INSERT INTO users (id, role, email_index, email_enc, display_name_enc, password_hash,"
            " must_change_password, status, failed_login_count, password_changed_at, version,"
            " created_at, updated_at) VALUES (?, 'PARENT', ?, x'00', x'00', 'x', 0, 'ACTIVE', 0,"
            " ?, 1, ?, ?)",
            (parent_id, uuid.uuid4().bytes * 2, now, now, now),
        )
        for deleted in (None, None, now):
            db.execute(
                "INSERT INTO children (id, parent_id, display_name_enc, age_band, time_zone,"
                " version, created_at, updated_at, deleted_at) VALUES (?, ?, x'00', 'AGE_6_11',"
                " 'Europe/Berlin', 1, ?, ?, ?)",
                (str(uuid.uuid4()), parent_id, now, now, deleted),
            )
    copy = tmp_path / "before.sqlite3"
    shutil.copyfile(path, copy)

    migrate(path)
    with contextlib.closing(sqlite3.connect(path)) as db:
        versions = db.execute(
            "SELECT p.child_id, v.version FROM policies p JOIN policy_versions v"
            " ON v.policy_id = p.id WHERE p.scope = 'CHILD'"
        ).fetchall()
        audit = db.execute(
            "SELECT actor_role, origin, source_ip_enc FROM policy_audit_records"
        ).fetchall()
    assert [v for _, v in versions] == [1, 1]  # live children only
    assert audit == [("SYSTEM", "migration:0005_policies", None)] * 2
