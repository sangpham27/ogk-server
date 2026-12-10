"""The database itself enforces who may write a household audit entry (T283; FR-022a, R-14).

Migration 0003 extends ``household_audit_records`` to device changes. Every entry names its actor
type: the parent (with ``actor_user_id``), the device (with ``actor_device_id``), or the system
(neither). Only a system entry, the automatic revocation after refresh reuse, may lack a source
address. These tests write raw SQL, bypassing the application, so they prove the constraints live
in the schema and not only in the code.
"""

from __future__ import annotations

import contextlib
import sqlite3
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-022a", "FR-074")]

NOW = "2026-12-05T00:00:00.000000Z"
PARENT_ID = str(uuid.uuid4())
DEVICE_ID = str(uuid.uuid4())
IP = b"encrypted-address"  # the column holds ciphertext; its content is irrelevant here


@pytest.fixture
def db(migrated_db: Path) -> Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(migrated_db, isolation_level=None)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            "INSERT INTO users (id, role, email_index, email_enc, display_name_enc, password_hash,"
            " must_change_password, status, failed_login_count, password_changed_at, version,"
            " created_at, updated_at) VALUES (?, 'PARENT', ?, x'00', x'00', 'x', 0, 'ACTIVE', 0,"
            " ?, 1, ?, ?)",
            (PARENT_ID, uuid.uuid4().bytes * 2, NOW, NOW, NOW),
        )
        yield conn


def insert(
    db: sqlite3.Connection,
    *,
    actor_type: str,
    actor_user_id: str | None,
    actor_device_id: str | None,
    source_ip_enc: bytes | None,
    action: str = "DEVICE_REVOKED",
    target_type: str = "DEVICE",
    hash_version: int = 2,
) -> None:
    seq = db.execute(
        "SELECT coalesce(max(seq), 0) + 1 FROM household_audit_records WHERE parent_id = ?",
        (PARENT_ID,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO household_audit_records (id, parent_id, seq, action, target_type, target_id,"
        " actor_type, actor_user_id, actor_device_id, occurred_at, source_ip_enc, previous_value,"
        " new_value, prev_hash, record_hash, hash_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
        ' ?, \'{"status":"ACTIVE"}\', \'{"status":"REVOKED"}\', ?, ?, ?)',
        (
            str(uuid.uuid4()),
            PARENT_ID,
            seq,
            action,
            target_type,
            DEVICE_ID,
            actor_type,
            actor_user_id,
            actor_device_id,
            NOW,
            source_ip_enc,
            bytes(32),
            bytes(32),
            hash_version,
        ),
    )


@pytest.mark.parametrize(
    ("actor_type", "user", "device"),
    [("PARENT", PARENT_ID, None), ("DEVICE", None, DEVICE_ID)],
    ids=["parent", "device"],
)
def test_a_parent_or_device_entry_without_a_source_address_is_rejected(
    db: sqlite3.Connection, actor_type: str, user: str | None, device: str | None
) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="actor_has_source_ip"):
        insert(
            db,
            actor_type=actor_type,
            actor_user_id=user,
            actor_device_id=device,
            source_ip_enc=None,
        )
    assert db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("actor_type", "user", "device"),
    [("PARENT", PARENT_ID, None), ("DEVICE", None, DEVICE_ID)],
    ids=["parent", "device"],
)
def test_a_parent_or_device_entry_with_a_source_address_is_accepted(
    db: sqlite3.Connection, actor_type: str, user: str | None, device: str | None
) -> None:
    insert(db, actor_type=actor_type, actor_user_id=user, actor_device_id=device, source_ip_enc=IP)
    assert db.execute("SELECT actor_type FROM household_audit_records").fetchone()[0] == actor_type


@pytest.mark.parametrize("source_ip_enc", [None, IP], ids=["no-ip", "ip"])
def test_a_system_entry_may_lack_a_source_address(
    db: sqlite3.Connection, source_ip_enc: bytes | None
) -> None:
    insert(
        db,
        actor_type="SYSTEM",
        actor_user_id=None,
        actor_device_id=None,
        source_ip_enc=source_ip_enc,
    )
    assert db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0] == 1


@pytest.mark.parametrize(
    ("actor_type", "user", "device"),
    [
        ("PARENT", None, None),  # a parent entry must name the parent
        ("PARENT", PARENT_ID, DEVICE_ID),  # ... and only the parent
        ("DEVICE", None, None),  # a device entry must name the device
        ("DEVICE", PARENT_ID, DEVICE_ID),  # ... and only the device
        ("SYSTEM", PARENT_ID, None),  # a system entry names no parent
        ("SYSTEM", None, DEVICE_ID),  # ... and no device
    ],
    ids=[
        "parent-unnamed",
        "parent-and-device",
        "device-unnamed",
        "device-and-parent",
        "system-with-parent",
        "system-with-device",
    ],
)
def test_the_actor_columns_must_match_the_actor_type(
    db: sqlite3.Connection, actor_type: str, user: str | None, device: str | None
) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="actor_identity"):
        insert(
            db, actor_type=actor_type, actor_user_id=user, actor_device_id=device, source_ip_enc=IP
        )


def test_an_unknown_actor_type_is_rejected(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="actor_type"):
        insert(
            db, actor_type="ADMIN", actor_user_id=PARENT_ID, actor_device_id=None, source_ip_enc=IP
        )


@pytest.mark.parametrize(
    ("action", "target_type"),
    [
        ("ENROLLMENT_CODE_ISSUED", "ENROLLMENT_CODE"),
        ("DEVICE_ENROLLED", "DEVICE"),
        ("DEVICE_RENAMED", "DEVICE"),
        ("DEVICE_REVOKED", "DEVICE"),
        ("DEVICE_REMOVED", "DEVICE"),
    ],
)
def test_the_device_actions_are_accepted(
    db: sqlite3.Connection, action: str, target_type: str
) -> None:
    insert(
        db,
        actor_type="PARENT",
        actor_user_id=PARENT_ID,
        actor_device_id=None,
        source_ip_enc=IP,
        action=action,
        target_type=target_type,
    )


def test_an_unknown_action_or_target_is_still_rejected(db: sqlite3.Connection) -> None:
    common = {"actor_type": "PARENT", "actor_user_id": PARENT_ID, "actor_device_id": None}
    with pytest.raises(sqlite3.IntegrityError, match="ck_household_audit_records_action"):
        insert(db, **common, source_ip_enc=IP, action="DEVICE_DELETED")  # type: ignore[arg-type]
    with pytest.raises(sqlite3.IntegrityError, match="ck_household_audit_records_target_type"):
        insert(db, **common, source_ip_enc=IP, target_type="POLICY")  # type: ignore[arg-type]


def test_entries_stay_append_only_after_the_rebuild(db: sqlite3.Connection) -> None:
    """0003 rebuilds the table; its triggers must come back (data-model.md §6)."""
    insert(db, actor_type="SYSTEM", actor_user_id=None, actor_device_id=None, source_ip_enc=None)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("UPDATE household_audit_records SET new_value = NULL")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("DELETE FROM household_audit_records")


@pytest.mark.parametrize(
    ("user", "device"),
    [(PARENT_ID, None), (None, DEVICE_ID), (None, None)],
    ids=["names-a-parent", "names-a-device", "names-no-one"],
)
def test_an_entry_without_an_actor_type_is_rejected(
    db: sqlite3.Connection, user: str | None, device: str | None
) -> None:
    """Every writer states its actor (T296, migration 0004). At 0003 an omitted actor_type
    defaulted to PARENT, for writers from before 0003 (tests/integration/platform/
    test_migration_0004.py)."""
    with pytest.raises(sqlite3.IntegrityError, match=r"NOT NULL constraint failed: .*actor_type"):
        db.execute(
            "INSERT INTO household_audit_records (id, parent_id, seq, action, target_type,"
            " target_id, actor_user_id, actor_device_id, occurred_at, source_ip_enc, prev_hash,"
            " record_hash, hash_version) VALUES (?, ?, 1, 'DEVICE_REVOKED', 'DEVICE', ?, ?, ?, ?,"
            " ?, ?, ?, 2)",
            (str(uuid.uuid4()), PARENT_ID, DEVICE_ID, user, device, NOW, IP, bytes(32), bytes(32)),
        )


def test_a_parent_entry_without_a_hash_version_is_rejected(db: sqlite3.Connection) -> None:
    """Every writer states its hash version (T296, migration 0004); at 0003 it defaulted to 1."""
    with pytest.raises(sqlite3.IntegrityError, match=r"NOT NULL constraint failed: .*hash_version"):
        db.execute(
            "INSERT INTO household_audit_records (id, parent_id, seq, action, target_type,"
            " target_id, actor_type, actor_user_id, occurred_at, source_ip_enc, prev_hash,"
            " record_hash) VALUES (?, ?, 1, 'CHILD_UPDATED', 'CHILD', ?, 'PARENT', ?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                PARENT_ID,
                str(uuid.uuid4()),
                PARENT_ID,
                NOW,
                IP,
                bytes(32),
                bytes(32),
            ),
        )


# --------------------------------------------------------------------- hash version (R-14, T287)
@pytest.mark.parametrize(
    ("actor_type", "user", "device", "ip"),
    [("DEVICE", None, DEVICE_ID, IP), ("SYSTEM", None, None, None)],
    ids=["device", "system"],
)
def test_only_parent_entries_may_use_the_us1_hash_formula(
    db: sqlite3.Connection, actor_type: str, user: str | None, device: str | None, ip: bytes | None
) -> None:
    """Version 1 does not hash the actor type or device, so it is allowed for PARENT only."""
    with pytest.raises(sqlite3.IntegrityError, match="hash_version_1_is_parent"):
        insert(
            db,
            actor_type=actor_type,
            actor_user_id=user,
            actor_device_id=device,
            source_ip_enc=ip,
            hash_version=1,
        )


@pytest.mark.parametrize("version", [0, 4])  # 3 is valid from 0005 (R-39)
def test_an_unknown_hash_version_is_rejected(db: sqlite3.Connection, version: int) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="ck_household_audit_records_hash_version"):
        insert(
            db,
            actor_type="PARENT",
            actor_user_id=PARENT_ID,
            actor_device_id=None,
            source_ip_enc=IP,
            hash_version=version,
        )
