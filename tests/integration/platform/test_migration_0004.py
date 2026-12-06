"""Migration 0004: every household audit writer states its actor (T296; FR-022a, R-14).

0003 gave ``household_audit_records.actor_type`` the default ``'PARENT'`` so that writers from
before 0003 stayed valid. Every writer now names its actor, so 0004 drops the default: an entry
without ``actor_type`` is rejected instead of silently becoming a parent entry.

The table is rebuilt (SQLite cannot drop a default in place). The rebuild keeps every row with
every value in its order, the hash chains, every constraint and both triggers; the downgrade
restores the exact 0003 table, default included.
"""

from __future__ import annotations

import shutil
import sqlite3
import uuid
from pathlib import Path

import pytest

from ogk.platform.config import Settings
from ogk.platform.security.cipher import FieldCipher
from tests._support.db import downgrade, migrate
from tests.integration.platform.test_migration_0003 import (
    ISO,
    T0,
    add_household_chain,
    add_parent,
    add_security_events,
    add_system_entry,
    connect,
    household_rows,
    revision,
    schema_objects,
    security_rows,
    table_sql,
    verify_all_chains,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-022a", "FR-074", "NFR-010")]

TABLE = "household_audit_records"


@pytest.fixture
def cipher(settings: Settings) -> FieldCipher:
    return FieldCipher(settings.data_key_bytes(), settings.active_data_key_id)


@pytest.fixture
def at_0003(tmp_path: Path, cipher: FieldCipher, settings: Settings) -> Path:
    """A 0003 database, at the application's path, holding US1 (version 1) chains, security
    events, and a version-2 system entry."""
    original = tmp_path / "original" / "ogk.sqlite3"
    original.parent.mkdir()
    migrate(original, "0002")
    with connect(original) as db:
        for count in (4, 2):
            parent_id = uuid.uuid4()
            add_parent(db, parent_id)
            add_household_chain(db, cipher, parent_id, count)
            add_security_events(db, cipher, parent_id)
    migrate(original, "0003")
    settings.database_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(original, settings.database_file)
    return settings.database_file


def insert_entry(
    path: Path,
    *,
    user: str | None,
    device: str | None,
    actor_type: str | None = None,
    hash_version: int | None = None,
) -> None:
    """Insert an entry, leaving out ``actor_type`` and ``hash_version`` when they are None."""
    stated = {"actor_type": actor_type, "hash_version": hash_version}
    extra = [name for name, value in stated.items() if value is not None]
    with connect(path) as db:
        parent_id, seq = db.execute(
            f"SELECT parent_id, max(seq) + 1 FROM {TABLE} GROUP BY parent_id LIMIT 1"  # noqa: S608
        ).fetchone()
        columns = (
            "id, parent_id, seq, action, target_type, target_id, actor_user_id, actor_device_id,"
            " occurred_at, source_ip_enc, prev_hash, record_hash"
        )
        db.execute(
            f"INSERT INTO {TABLE} ({columns}{''.join(', ' + c for c in extra)})"  # noqa: S608
            f" VALUES (?, ?, ?, 'DEVICE_REVOKED', 'DEVICE', ?, ?, ?, ?, x'00', ?, ?"
            f"{', ?' * len(extra)})",
            (
                str(uuid.uuid4()),
                parent_id,
                seq,
                str(uuid.uuid4()),
                user,
                device,
                T0.strftime(ISO),
                bytes(32),
                bytes(32),
                *(stated[c] for c in extra),
            ),
        )


def insert_without_actor_type(path: Path, *, user: str | None, device: str | None) -> None:
    insert_entry(path, user=user, device=device, hash_version=2)


def a_parent(path: Path) -> str:
    with connect(path) as db:
        return str(db.execute(f"SELECT parent_id FROM {TABLE} LIMIT 1").fetchone()[0])  # noqa: S608


def test_at_0003_an_omitted_actor_type_still_defaults_to_parent(at_0003: Path) -> None:
    """The behaviour 0004 removes; the identity CHECK already refused a disguised entry."""
    assert revision(at_0003) == "0003"
    with connect(at_0003) as db:
        parent = db.execute(f"SELECT parent_id FROM {TABLE} LIMIT 1").fetchone()[0]  # noqa: S608
    insert_without_actor_type(at_0003, user=parent, device=None)
    with connect(at_0003) as db:
        last = db.execute(
            f"SELECT actor_type FROM {TABLE} ORDER BY rowid DESC LIMIT 1"  # noqa: S608
        ).fetchone()
    assert last == ("PARENT",)
    for user, device in ((None, str(uuid.uuid4())), (None, None)):
        with pytest.raises(sqlite3.IntegrityError, match="actor_identity"):
            insert_without_actor_type(at_0003, user=user, device=device)


def test_upgrading_drops_the_default_and_keeps_everything_else(
    at_0003: Path, settings: Settings
) -> None:
    add_system_entry(at_0003)  # a placeholder hash: its household's chain does not verify
    chains = verify_all_chains(settings, at_0003)
    assert chains.count(True) == 1
    rows, events = household_rows(at_0003), security_rows(at_0003)
    before = schema_objects(at_0003, TABLE)
    sql_0003 = table_sql(at_0003, TABLE)
    assert sql_0003 is not None
    assert "DEFAULT 'PARENT'" in sql_0003
    assert "hash_version INTEGER DEFAULT 1 NOT NULL" in sql_0003

    migrate(at_0003, "0004")

    assert revision(at_0003) == "0004"
    sql_0004 = table_sql(at_0003, TABLE)
    assert sql_0004 is not None
    assert "DEFAULT" not in sql_0004
    assert sql_0004 == sql_0003.replace(" DEFAULT 'PARENT'", "").replace(" DEFAULT 1", "")
    assert schema_objects(at_0003, TABLE) == before  # constraints, index, both triggers
    assert household_rows(at_0003) == rows  # every value, in order
    assert security_rows(at_0003) == events
    assert verify_all_chains(settings, at_0003) == chains
    with connect(at_0003) as db:
        parent = db.execute(f"SELECT parent_id FROM {TABLE} LIMIT 1").fetchone()[0]  # noqa: S608
    with pytest.raises(sqlite3.IntegrityError, match=r"NOT NULL constraint failed: .*actor_type"):
        insert_without_actor_type(at_0003, user=parent, device=None)
    with pytest.raises(sqlite3.IntegrityError, match=r"NOT NULL constraint failed: .*hash_version"):
        insert_entry(at_0003, user=parent, device=None, actor_type="PARENT")
    with connect(at_0003) as db, pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(f"UPDATE {TABLE} SET new_value = NULL")  # noqa: S608


def test_downgrade_restores_the_exact_0003_table_then_reupgrades(
    at_0003: Path, settings: Settings
) -> None:
    add_system_entry(at_0003)
    chains = verify_all_chains(settings, at_0003)
    rows = household_rows(at_0003)
    sql_0003 = table_sql(at_0003, TABLE)
    objects_0003 = schema_objects(at_0003, TABLE)

    migrate(at_0003, "0004")
    downgrade(at_0003, "0003")

    assert revision(at_0003) == "0003"
    assert table_sql(at_0003, TABLE) == sql_0003
    assert schema_objects(at_0003, TABLE) == objects_0003
    assert household_rows(at_0003) == rows

    migrate(at_0003, "0004")
    assert revision(at_0003) == "0004"
    assert household_rows(at_0003) == rows
    assert verify_all_chains(settings, at_0003) == chains


def test_at_0003_a_parent_entry_without_a_hash_version_is_version_1(at_0003: Path) -> None:
    """The other default 0004 removes: a US1-era writer that named neither column."""
    insert_entry(at_0003, user=a_parent(at_0003), device=None)
    with connect(at_0003) as db:
        last = db.execute(
            f"SELECT actor_type, hash_version FROM {TABLE} ORDER BY rowid DESC LIMIT 1"  # noqa: S608
        ).fetchone()
    assert last == ("PARENT", 1)
