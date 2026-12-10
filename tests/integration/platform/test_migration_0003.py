"""Migration 0003 on an existing 0002 database (T088, T283; data-model.md §6).

0002 is deployed, so 0003 must carry every US1 record across unchanged:

- ``household_audit_records`` is rebuilt for device changes (FR-022a). Each US1 row keeps every
  value, becomes ``actor_type = 'PARENT'`` with ``hash_version = 1`` (the US1 formula), and its
  hash chain still verifies. New entries are version 2, whose hash also covers the actor
  (R-14).
- ``security_events`` is rebuilt to add the ``device_id`` foreign key. Its rows and its two
  triggers survive.
- Downgrading restores the exact 0002 table, and refuses (changing nothing) while device or
  system entries, or any version-2 entry, exist: 0002 could not hold them or verify them.

Every test works on a copy of a 0002 database and checks that the original is untouched. The
tests migrate to 0003 itself; 0004 (T296) is tested in test_migration_0004.py.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import shutil
import sqlite3
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.audit.domain.records import GENESIS_HASH, HouseholdAuditRecord, to_json_text
from ogk.modules.audit.infrastructure.store import HOUSEHOLD_IP_AAD, SECURITY_IP_AAD
from ogk.platform.config import Settings
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.value_objects import UtcInstant
from tests._support.accounts import (
    NEW_PASSWORD,
    active_parent,
    bootstrap_admin,
    change_password,
    create_child,
    sign_in,
)
from tests._support.db import downgrade, migrate

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-022a", "FR-074", "NFR-010")]

HOUSEHOLD_COLUMNS_0002 = (
    "id, parent_id, seq, action, target_type, target_id, actor_user_id, occurred_at,"
    " source_ip_enc, previous_value, new_value, prev_hash, record_hash"
)
DEVICE_TABLES = (
    "enrollment_codes",
    "devices",
    "device_credentials",
    "device_status",
    "device_daily_usage",
)
T0 = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)
ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


# --------------------------------------------------------------------- helpers
@contextlib.contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn


def revision(path: Path) -> str:
    with connect(path) as db:
        return str(db.execute("SELECT version_num FROM alembic_version").fetchone()[0])


def household_rows(path: Path) -> list[tuple[Any, ...]]:
    with connect(path) as db:
        return db.execute(
            f"SELECT {HOUSEHOLD_COLUMNS_0002} FROM household_audit_records ORDER BY parent_id, seq"  # noqa: S608
        ).fetchall()


def security_rows(path: Path) -> list[tuple[Any, ...]]:
    with connect(path) as db:
        return db.execute("SELECT * FROM security_events ORDER BY id").fetchall()


def table_sql(path: Path, table: str) -> str | None:
    with connect(path) as db:
        row = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        return None if row is None else str(row[0])


def schema_objects(path: Path, table: str) -> set[tuple[str, str, str]]:
    """Indexes and triggers of a table, with their SQL (auto-indexes have none)."""
    with connect(path) as db:
        return {
            (kind, name, sql or "")
            for kind, name, sql in db.execute(
                "SELECT type, name, sql FROM sqlite_master WHERE tbl_name=? AND type IN"
                " ('index','trigger')",
                (table,),
            )
        }


def add_parent(db: sqlite3.Connection, parent_id: uuid.UUID) -> None:
    now = T0.strftime(ISO)
    db.execute(
        "INSERT INTO users (id, role, email_index, email_enc, display_name_enc, password_hash,"
        " must_change_password, status, failed_login_count, password_changed_at, version,"
        " created_at, updated_at) VALUES (?, 'PARENT', ?, x'00', x'00', 'x', 0, 'ACTIVE', 0,"
        " ?, 1, ?, ?)",
        (str(parent_id), parent_id.bytes * 2, now, now, now),
    )


def add_household_chain(
    db: sqlite3.Connection, cipher: FieldCipher, parent_id: uuid.UUID, count: int
) -> None:
    """Records built with the real domain hashing and cipher, as the US1 recorder writes them."""
    actions = ("PASSWORD_CHANGED", "CHILD_CREATED", "CHILD_UPDATED", "PROFILE_UPDATED")
    prev = GENESIS_HASH
    for seq in range(1, count + 1):
        action = actions[(seq - 1) % len(actions)]
        child = action.startswith("CHILD")
        record = HouseholdAuditRecord(
            id=uuid.uuid4(),
            parent_id=parent_id,
            seq=seq,
            action=action,
            target_type="CHILD" if child else "PARENT_ACCOUNT",
            target_id=uuid.uuid4() if child else parent_id,
            actor_type="PARENT",
            actor_user_id=parent_id,
            actor_device_id=None,
            occurred_at=UtcInstant(T0 + dt.timedelta(minutes=seq)),
            source_ip=f"203.0.113.{seq}",
            previous_value=None if seq == 1 else to_json_text({"display_name": "[changed]"}),
            new_value=to_json_text({"display_name": "[changed]", "n": seq}),
            prev_hash=prev,
            hash_version=1,  # the US1 formula, as 0002 wrote it
        )
        record_hash = record.computed_hash()
        db.execute(
            f"INSERT INTO household_audit_records ({HOUSEHOLD_COLUMNS_0002})"  # noqa: S608
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(record.id),
                str(parent_id),
                seq,
                record.action,
                record.target_type,
                str(record.target_id),
                str(parent_id),
                record.occurred_at.value.strftime(ISO),
                cipher.encrypt(record.source_ip, aad=HOUSEHOLD_IP_AAD),
                record.previous_value,
                record.new_value,
                record.prev_hash,
                record_hash,
            ),
        )
        prev = record_hash


def add_security_events(db: sqlite3.Connection, cipher: FieldCipher, user_id: uuid.UUID) -> None:
    for minute, kind in enumerate(("LOGIN_FAILED", "LOGIN_SUCCEEDED", "PASSWORD_CHANGED")):
        when = (T0 + dt.timedelta(minutes=minute)).strftime(ISO)
        db.execute(
            "INSERT INTO security_events (id, type, user_id, device_id, occurred_at, source_ip_enc,"
            " reason_code, created_at) VALUES (?, ?, ?, NULL, ?, ?, NULL, ?)",
            (
                str(uuid.uuid4()),
                kind,
                str(user_id),
                when,
                cipher.encrypt("198.51.100.7", aad=SECURITY_IP_AAD),
                when,
            ),
        )


@pytest.fixture
def cipher(settings: Settings) -> FieldCipher:
    return FieldCipher(settings.data_key_bytes(), settings.active_data_key_id)


@pytest.fixture
def original(tmp_path: Path, cipher: FieldCipher) -> Path:
    """A 0002 database holding two households' US1 audit chains and security events."""
    path = tmp_path / "original" / "ogk.sqlite3"
    path.parent.mkdir()
    migrate(path, "0002")
    with connect(path) as db:
        for count in (5, 3):
            parent_id = uuid.uuid4()
            add_parent(db, parent_id)
            add_household_chain(db, cipher, parent_id, count)
            add_security_events(db, cipher, parent_id)
    return path


@pytest.fixture
def work(original: Path, settings: Settings) -> Path:
    """A copy of the 0002 database, at the path the application's settings point to."""
    settings.database_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(original, settings.database_file)
    return settings.database_file


def _verify_through_the_application(settings: Settings, path: Path) -> list[bool]:
    from ogk.bootstrap import build_container  # noqa: PLC0415 - needs the migrated database
    from ogk.modules.audit.public import verify_household_audit_chain  # noqa: PLC0415

    container = build_container(settings)
    try:
        with connect(path) as db:
            parents = [uuid.UUID(p) for (p,) in db.execute("SELECT id FROM users")]
        recorder = container.business.audit
        return [
            container.uow.run(
                lambda u, p=p: verify_household_audit_chain(u, recorder, p), write=False
            )
            for p in parents
        ]
    finally:
        container.engine.dispose()


def remove_soon(path: Path, attempts: int = 20, pause: float = 0.05) -> None:
    """Remove ``path``, retrying briefly: on Windows another process (a virus scanner, the
    search indexer) may hold a just-closed file for a moment. Every engine is disposed first."""
    for attempt in range(attempts):
        try:
            path.unlink(missing_ok=True)
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(pause)
        else:
            return


def verify_all_chains(settings: Settings, path: Path) -> list[bool]:
    """Each household's chain, verified by the application.

    The application's models describe the head schema, so a database at an older revision is
    verified on a head upgrade of itself, then restored byte for byte. Every later revision keeps
    the rows and hashes of this table (its own migration tests), so this checks the chain as
    stored.
    """
    assert path == settings.database_file
    with connect(path) as db:
        at_head = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'policies'"
        ).fetchone()
    if at_head:
        return _verify_through_the_application(settings, path)
    snapshot = path.with_name(f"{path.name}.before-verify")
    shutil.copyfile(path, snapshot)
    try:
        migrate(path)
        return _verify_through_the_application(settings, path)
    finally:
        for leftover in (path.with_name(f"{path.name}-wal"), path.with_name(f"{path.name}-shm")):
            remove_soon(leftover)
        shutil.copyfile(snapshot, path)
        snapshot.unlink()


def add_system_entry(path: Path) -> None:
    with connect(path) as db:
        parent_id, seq = db.execute(
            "SELECT parent_id, max(seq) + 1 FROM household_audit_records GROUP BY parent_id LIMIT 1"
        ).fetchone()
        db.execute(
            "INSERT INTO household_audit_records (id, parent_id, seq, action, target_type,"
            " target_id, actor_type, actor_user_id, actor_device_id, occurred_at, source_ip_enc,"
            " previous_value, new_value, prev_hash, record_hash, hash_version) VALUES (?, ?, ?,"
            " 'DEVICE_REVOKED', 'DEVICE', ?, 'SYSTEM', NULL, NULL, ?, NULL, NULL, NULL, ?, ?, 2)",
            (
                str(uuid.uuid4()),
                parent_id,
                seq,
                str(uuid.uuid4()),
                T0.strftime(ISO),
                bytes(32),
                bytes(32),
            ),
        )


# --------------------------------------------------------------------- tests
def test_the_fixture_is_a_real_0002_database(original: Path) -> None:
    assert revision(original) == "0002"
    assert table_sql(original, "devices") is None
    assert len(household_rows(original)) == 8


def test_upgrading_keeps_every_us1_household_audit_record(
    original: Path, work: Path, settings: Settings
) -> None:
    before = household_rows(original)
    migrate(work, "0003")

    assert revision(work) == "0003"
    assert household_rows(work) == before  # every value of every row, in order
    with connect(work) as db:
        actors = db.execute(
            "SELECT DISTINCT actor_type, actor_device_id, hash_version FROM household_audit_records"
        ).fetchall()
    assert actors == [("PARENT", None, 1)]
    assert all(verify_all_chains(settings, work))
    assert revision(original) == "0002"  # the original was never touched
    assert household_rows(original) == before


def test_upgrading_keeps_security_events_and_their_triggers(original: Path, work: Path) -> None:
    before = security_rows(original)
    triggers_before = {o for o in schema_objects(original, "security_events") if o[0] == "trigger"}
    migrate(work, "0003")

    assert security_rows(work) == before
    assert {o for o in schema_objects(work, "security_events") if o[0] == "trigger"} == (
        triggers_before
    )
    with connect(work) as db:
        fks = {(r[3], r[2]) for r in db.execute("PRAGMA foreign_key_list('security_events')")}
        assert ("device_id", "devices") in fks
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("UPDATE security_events SET type = 'X'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("DELETE FROM security_events")


def test_downgrade_restores_the_exact_0002_schema_and_rows_then_reupgrades(
    original: Path, work: Path, settings: Settings
) -> None:
    rows = household_rows(original)
    events = security_rows(original)
    migrate(work, "0003")
    downgrade(work, "0002")

    assert revision(work) == "0002"
    for table in ("household_audit_records", "security_events"):
        assert table_sql(work, table) == table_sql(original, table)
        assert schema_objects(work, table) == schema_objects(original, table)
    for table in DEVICE_TABLES:
        assert table_sql(work, table) is None
    assert household_rows(work) == rows
    assert security_rows(work) == events

    migrate(work, "0003")
    assert revision(work) == "0003"
    assert household_rows(work) == rows
    assert security_rows(work) == events
    assert all(verify_all_chains(settings, work))


def test_downgrade_refuses_while_device_or_system_entries_exist(original: Path, work: Path) -> None:
    """0002 cannot hold them; dropping them would lose audit records, so nothing changes."""
    migrate(work, "0003")
    add_system_entry(work)
    rows = household_rows(work)
    sql = table_sql(work, "household_audit_records")

    with pytest.raises(Exception, match="household_audit_records"):
        downgrade(work, "0002")

    assert revision(work) == "0003"
    assert household_rows(work) == rows
    assert table_sql(work, "household_audit_records") == sql
    for table in DEVICE_TABLES:
        assert table_sql(work, table) is not None


def add_parent_entry(settings: Settings, path: Path) -> uuid.UUID:
    """A version-2 parent entry continuing a household's US1 chain, hashed by the domain code the
    recorder uses (the application's models describe the head schema, so it is inserted raw)."""
    cipher = FieldCipher(settings.data_key_bytes(), settings.active_data_key_id)
    with connect(path) as db:
        (parent,) = db.execute(
            "SELECT parent_id FROM household_audit_records GROUP BY parent_id LIMIT 1"
        ).fetchone()
        seq, prev = db.execute(
            "SELECT seq, record_hash FROM household_audit_records WHERE parent_id = ?"
            " ORDER BY seq DESC LIMIT 1",
            (parent,),
        ).fetchone()
        parent_id = uuid.UUID(parent)
        record = HouseholdAuditRecord(
            id=uuid.uuid4(),
            parent_id=parent_id,
            seq=seq + 1,
            action="PROFILE_UPDATED",
            target_type="PARENT_ACCOUNT",
            target_id=parent_id,
            actor_type="PARENT",
            actor_user_id=parent_id,
            actor_device_id=None,
            occurred_at=UtcInstant(T0 + dt.timedelta(hours=1)),
            source_ip="203.0.113.9",
            previous_value=to_json_text({"display_name": "[changed]"}),
            new_value=to_json_text({"display_name": "[changed]"}),
            prev_hash=bytes(prev),
            hash_version=2,  # what the recorder writes from 0003
        )
        db.execute(
            f"INSERT INTO household_audit_records ({HOUSEHOLD_COLUMNS_0002}, actor_type,"  # noqa: S608
            " actor_device_id, hash_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?)",
            (
                str(record.id),
                parent,
                record.seq,
                record.action,
                record.target_type,
                str(record.target_id),
                parent,
                record.occurred_at.value.strftime(ISO),
                cipher.encrypt(record.source_ip, aad=HOUSEHOLD_IP_AAD),
                record.previous_value,
                record.new_value,
                record.prev_hash,
                record.computed_hash(),
                "PARENT",
                None,
                2,
            ),
        )
    return parent_id


def test_a_chain_of_us1_entries_continues_with_version_2_entries(
    original: Path, work: Path, settings: Settings
) -> None:
    migrate(work, "0003")
    parent_id = add_parent_entry(settings, work)
    with connect(work) as db:
        versions = db.execute(
            "SELECT hash_version FROM household_audit_records WHERE parent_id = ? ORDER BY seq",
            (str(parent_id),),
        ).fetchall()
    assert [v for (v,) in versions][-1] == 2
    assert {v for (v,) in versions[:-1]} == {1}
    assert all(verify_all_chains(settings, work))


def test_downgrade_refuses_once_a_version_2_entry_exists(
    original: Path, work: Path, settings: Settings
) -> None:
    """0002 code would check a version-2 entry with the US1 formula and call the chain broken."""
    migrate(work, "0003")
    add_parent_entry(settings, work)
    rows = household_rows(work)
    sql = table_sql(work, "household_audit_records")

    with pytest.raises(Exception, match="household_audit_records"):
        downgrade(work, "0002")

    assert revision(work) == "0003"
    assert household_rows(work) == rows
    assert table_sql(work, "household_audit_records") == sql
    assert all(verify_all_chains(settings, work))


def test_records_written_by_the_us1_application_stay_verifiable_at_head(
    business_app: Any, bclient: TestClient, settings: Settings
) -> None:
    """Real US1 flows at head write current-version entries (3 from 0005, R-39); their chains
    verify, and the downgrade refuses rather than leave entries that an older schema could not
    verify. 0005 is the first to refuse now (hash version 3 rows), before anything changes."""
    admin_account = bootstrap_admin(business_app)
    admin = sign_in(business_app, admin_account.email, admin_account.password)
    account = active_parent(business_app, bclient, admin, "pat@example.test", "Pat")
    parent = sign_in(business_app, account.email, account.password)
    assert create_child(bclient, parent).status_code == 201
    assert change_password(bclient, parent, account.password, NEW_PASSWORD).status_code == 204
    business_app.state.container.engine.dispose()

    path = settings.database_file
    rows = household_rows(path)
    events = security_rows(path)
    assert len(rows) >= 3
    with connect(path) as db:
        versions = {v for (v,) in db.execute("SELECT hash_version FROM household_audit_records")}
    assert versions == {3}
    assert all(verify_all_chains(settings, path))

    with pytest.raises(Exception, match=r"household_audit_records holds .* hash version 3"):
        downgrade(path, "0002")
    assert revision(path) == "0005"
    assert household_rows(path) == rows
    assert security_rows(path) == events
