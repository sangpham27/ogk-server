"""Issuing a command, inside one ``BEGIN IMMEDIATE`` transaction (tasks T371, T372, T163;
FR-056, FR-059, FR-115, FR-121; research R-69, R-70, R-75).

The sequence comes from ``devices.command_seq`` through ``devices.public.allocate_command_seq``,
which also refuses a device that is no longer ACTIVE (the revoke-wins check). A new LOCK or
UNLOCK supersedes every open LOCK and UNLOCK of the device in the same transaction; grants are
untouched. One ``COMMAND_ISSUED`` household record names the command and its type only. A
failure anywhere rolls back the sequence, the supersession, the command and the record together.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.bootstrap import build_container
from ogk.main import create_app
from ogk.modules.commands.public import delivery_payload
from ogk.modules.devices.public import allocate_command_seq
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.shared.domain.errors import Conflict
from tests.api.devices.conftest import EnrolledDevice, Household, enroll_new, revoke
from tests.integration.commands.conftest import (
    command_row,
    command_seq,
    issue_direct,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-056", "FR-059", "FR-115", "FR-121")]


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


# ----------------------------------------------------------------------------- the sequence
def test_allocate_command_seq_increments_and_refuses_an_inactive_device(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
) -> None:
    uow = business_app.state.container.uow
    parent, device_id = home.session.user_id, uuid.UUID(device.device_id)
    assert uow.run(lambda u: allocate_command_seq(u, parent, device_id)) == 1
    assert uow.run(lambda u: allocate_command_seq(u, parent, device_id)) == 2
    assert uow.run(lambda u: allocate_command_seq(u, uuid.uuid4(), device_id)) is None
    assert command_seq(db, device.device_id) == 2
    assert revoke(bclient, home, device.device_id).status_code == 200
    assert uow.run(lambda u: allocate_command_seq(u, parent, device_id)) is None
    assert command_seq(db, device.device_id) == 2


def test_the_seq_is_the_devices_counter_and_is_never_reused(
    business_app: Any, home: Household, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    first = issue_direct(business_app, home, device.device_id).command
    assert first.seq == 1 == command_seq(db, device.device_id)
    db.execute("DELETE FROM remote_commands WHERE device_id = ?", (device.device_id,))
    assert issue_direct(business_app, home, device.device_id).command.seq == 2


def test_two_concurrent_issues_get_two_numbers(
    business_app: Any, home: Household, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    seqs: list[int] = []
    start = threading.Barrier(2)

    def issue() -> None:
        start.wait()
        seqs.append(
            issue_direct(business_app, home, device.device_id, "GRANT_EXTRA_TIME").command.seq
        )

    threads = [threading.Thread(target=issue) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(seqs) == [1, 2]
    assert command_seq(db, device.device_id) == 2


# ----------------------------------------------------------------------------- supersession
def insert(db: sqlite3.Connection, device_id: str, kind: str, status: str, seq: int) -> str:
    """A command row written directly, in any status (seq above the device's counter)."""
    command_id = str(uuid.uuid4())
    parent_id = db.execute("SELECT parent_id FROM devices WHERE id = ?", (device_id,)).fetchone()[0]
    done = status in {"EXECUTED", "FAILED"}
    db.execute(
        "INSERT INTO remote_commands (id, parent_id, device_id, type, grant_minutes, seq, status,"
        " origin, created_at, expires_at, completed_at, failure_code) VALUES (?, ?, ?, ?, ?, ?, ?,"
        " 'PARENT', '2026-11-29T07:59:00.000000Z', '2026-11-29T08:09:00.000000Z', ?, ?)",
        (
            command_id,
            parent_id,
            device_id,
            kind,
            15 if kind == "GRANT_EXTRA_TIME" else None,
            seq,
            status,
            "2026-11-29T07:59:30.000000Z" if done else None,
            "ENFORCEMENT_ERROR" if status == "FAILED" else None,
        ),
    )
    return command_id


def test_a_lock_supersedes_every_open_lock_and_unlock_but_no_grant(
    business_app: Any, home: Household, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    open_ones = [
        insert(db, device.device_id, "LOCK", "PENDING", 101),
        insert(db, device.device_id, "UNLOCK", "DELIVERED", 102),
        insert(db, device.device_id, "LOCK", "ACKNOWLEDGED", 103),
    ]
    executed = insert(db, device.device_id, "UNLOCK", "EXECUTED", 104)
    failed = insert(db, device.device_id, "LOCK", "FAILED", 105)
    grant = insert(db, device.device_id, "GRANT_EXTRA_TIME", "DELIVERED", 106)
    newest = issue_direct(business_app, home, device.device_id, "LOCK").command
    for command_id in open_ones:
        row = command_row(db, command_id)
        assert (row["status"], row["closed_origin"]) == ("SUPERSEDED", "SUPERSEDED")
        assert row["superseded_by_id"] == str(newest.id)
        assert row["completed_at"] is not None
    assert command_row(db, executed)["status"] == "EXECUTED"  # terminal: untouched
    assert command_row(db, failed)["status"] == "FAILED"
    assert command_row(db, grant)["status"] == "DELIVERED"  # grants are never superseded
    assert command_row(db, newest.id)["status"] == "PENDING"


def test_a_grant_supersedes_nothing(
    business_app: Any, home: Household, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    lock = issue_direct(business_app, home, device.device_id).command
    issue_direct(business_app, home, device.device_id, "GRANT_EXTRA_TIME")
    assert command_row(db, lock.id)["status"] == "PENDING"


# ----------------------------------------------------------------------------- audit
def test_one_command_issued_record_with_the_command_and_its_type_only(
    business_app: Any, home: Household, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    command = issue_direct(business_app, home, device.device_id, "GRANT_EXTRA_TIME").command
    db.row_factory = sqlite3.Row
    (record,) = db.execute(
        "SELECT * FROM household_audit_records WHERE action = 'COMMAND_ISSUED'"
    ).fetchall()
    assert (record["actor_type"], record["actor_user_id"]) == ("PARENT", str(home.session.user_id))
    assert record["parent_id"] == str(home.session.user_id)
    assert (record["target_type"], record["target_id"]) == ("DEVICE", device.device_id)
    assert record["source_ip_enc"] is not None
    assert b"192.0.2.10" not in bytes(record["source_ip_enc"])
    assert record["previous_value"] is None
    assert json.loads(record["new_value"]) == {
        "command_id": str(command.id),
        "type": "GRANT_EXTRA_TIME",
    }


# ----------------------------------------------------------------------------- one transaction
def test_a_revoke_committed_before_the_write_wins(
    business_app: Any, home: Household, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    services = business_app.state.container.business.commands
    real = services.ctx.devices

    class RevokeAfterRead:
        """The first (read-only) lookup sees an ACTIVE device; a revoke commits right after."""

        calls = 0

        def device(self, uow: Any, parent_id: uuid.UUID, device_id: uuid.UUID) -> Any:
            entry = real.device(uow, parent_id, device_id)
            RevokeAfterRead.calls += 1
            if RevokeAfterRead.calls == 1:
                db.execute(
                    "UPDATE devices SET status = 'REVOKED' WHERE id = ?", (device.device_id,)
                )
            return entry

    services.ctx.devices = RevokeAfterRead()
    try:
        with pytest.raises(Conflict):
            issue_direct(business_app, home, device.device_id)
    finally:
        services.ctx.devices = real
    assert db.execute("SELECT count(*) FROM remote_commands").fetchone()[0] == 0
    assert command_seq(db, device.device_id) == 0
    audited = "SELECT count(*) FROM household_audit_records WHERE action = 'COMMAND_ISSUED'"
    assert db.execute(audited).fetchone()[0] == 0


def test_a_failure_after_the_insert_rolls_everything_back(
    business_app: Any,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock = issue_direct(business_app, home, device.device_id).command
    audit = business_app.state.container.business.commands.ctx.audit

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the audit write failed")

    monkeypatch.setattr(audit, "record_household_change", fail)
    with pytest.raises(RuntimeError):
        issue_direct(business_app, home, device.device_id, "UNLOCK")
    assert db.execute("SELECT count(*) FROM remote_commands").fetchone()[0] == 1
    assert command_row(db, lock.id)["status"] == "PENDING"  # the supersession rolled back
    assert command_seq(db, device.device_id) == 1


# ----------------------------------------------------------------------------- idempotency
def test_the_idempotency_key_survives_an_app_restart(
    business_app: Any,
    home: Household,
    device: EnrolledDevice,
    *,
    fake_clock: FakeClock,
    fast_hasher: Any,
    settings: Settings,
    db: sqlite3.Connection,
) -> None:
    key = str(uuid.uuid4())
    first = issue_direct(business_app, home, device.device_id, key=key)
    assert first.replay_of is None
    again = create_app(settings, build_container(settings, clock=fake_clock, hasher=fast_hasher))
    with TestClient(again, base_url="https://testserver"):
        replay = issue_direct(again, home, device.device_id, key=key)
    assert replay.command.id == first.command.id
    assert replay.replay_of == b"\x01" * 32
    assert db.execute("SELECT count(*) FROM remote_commands").fetchone()[0] == 1


# ----------------------------------------------------------------------------- privacy
@pytest.mark.req("FR-121")
def test_nothing_the_device_receives_names_the_parent(
    business_app: Any, home: Household, device: EnrolledDevice
) -> None:
    command = issue_direct(business_app, home, device.device_id, "GRANT_EXTRA_TIME").command
    payload = delivery_payload(command)
    assert set(payload) == {
        "command_id",
        "seq",
        "type",
        "grant_minutes",
        "created_at",
        "expires_at",
    }
    text = json.dumps(payload)
    assert str(home.session.user_id) not in text
    assert "parent" not in text.lower()
