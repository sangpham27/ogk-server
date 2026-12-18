"""Issue, list and read commands (tasks T155, T164; FR-056 - FR-062, FR-115, FR-118, FR-121;
spec US6; Contract Pack v1.5.0 ``issueCommand``, ``listDeviceCommands``, ``getCommand``).

Ownership is decided before anything else: another household's device, or a device whose child
is being deleted, is 404 even after ten requests (never 429). A REVOKED or REMOVED device is 409
``CONFLICT``. Then the per-device limit of 10 commands per 60 s (429 ``RATE_LIMITED`` with
``Retry-After``); refused requests and idempotent replays are not counted. Without a client
address the issue is 503 and nothing is created. A read shows an overdue command as ``EXPIRED``.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.api.commands.conftest import issue, listing, read
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    enroll_new,
    remove,
    revoke,
)
from tests.conftest import START

pytestmark = [
    pytest.mark.api,
    pytest.mark.req("FR-056", "FR-057", "FR-059", "FR-062", "FR-115", "FR-118", "FR-121"),
]

ISO = "%Y-%m-%dT%H:%M:%S.000Z"


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


def count(db: sqlite3.Connection, device_id: str | None = None) -> int:
    if device_id is None:
        return int(db.execute("SELECT count(*) FROM remote_commands").fetchone()[0])
    sql = "SELECT count(*) FROM remote_commands WHERE device_id = ?"
    return int(db.execute(sql, (device_id,)).fetchone()[0])


def audited(db: sqlite3.Connection) -> int:
    sql = "SELECT count(*) FROM household_audit_records WHERE action = 'COMMAND_ISSUED'"
    return int(db.execute(sql).fetchone()[0])


# ----------------------------------------------------------------------------- issue
@pytest.mark.parametrize("kind", ["LOCK", "UNLOCK"])
def test_a_lock_or_unlock_is_created_pending_for_10_minutes(
    bclient: TestClient, home: Household, device: EnrolledDevice, contract: Any, kind: str
) -> None:
    body = contract.assert_matches(
        issue(bclient, home.session, device.device_id, kind), "Command", 201
    )
    assert body["device_id"] == device.device_id
    assert (body["type"], body["status"], body["seq"]) == (kind, "PENDING", 1)
    assert (body["origin"], body["child_request_id"], body["grant_minutes"]) == (
        "PARENT",
        None,
        None,
    )
    assert body["created_at"] == START.strftime(ISO)
    assert body["expires_at"] == (START + dt.timedelta(minutes=10)).strftime(ISO)
    for step in ("delivered_at", "acknowledged_at", "completed_at", "failure_code"):
        assert body[step] is None


@pytest.mark.req("FR-065")  # US10 reuses the grant (T428)
def test_a_grant_is_15_minutes_until_the_childs_next_local_midnight(
    bclient: TestClient, home: Household, device: EnrolledDevice, contract: Any
) -> None:
    body = contract.assert_matches(
        issue(bclient, home.session, device.device_id, "GRANT_EXTRA_TIME"), "Command", 201
    )
    assert (body["type"], body["grant_minutes"], body["status"]) == (
        "GRANT_EXTRA_TIME",
        15,
        "PENDING",
    )
    # START is 08:00 UTC = 09:00 in Berlin (the child's zone): midnight is 23:00 UTC.
    assert body["expires_at"] == "2026-11-29T23:00:00.000Z"


def test_the_sequence_grows_per_device(
    bclient: TestClient, home: Household, device: EnrolledDevice
) -> None:
    other = enroll_new(bclient, home, fingerprint="fp-0123456789abcdef-other-pc")
    seqs = [
        issue(bclient, home.session, device.device_id, k).json()["seq"]
        for k in ("LOCK", "GRANT_EXTRA_TIME", "UNLOCK")
    ]
    assert seqs == [1, 2, 3]
    assert issue(bclient, home.session, other.device_id).json()["seq"] == 1


def test_another_households_device_is_not_found_even_after_ten_requests(
    bclient: TestClient,
    home: Household,
    *,
    neighbour: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    for _ in range(12):
        contract.assert_error(issue(bclient, neighbour.session, device.device_id), 404, "NOT_FOUND")
    contract.assert_error(issue(bclient, home.session, str(uuid.uuid4())), 404, "NOT_FOUND")
    assert count(db) == 0
    # none of them counted for the device: its owner still has the full ten
    assert all(issue(bclient, home.session, device.device_id).status_code == 201 for _ in range(10))


def test_a_device_whose_child_is_being_deleted_is_not_found(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    command_id = issue(bclient, home.session, device.device_id).json()["id"]
    db.execute("UPDATE devices SET status = 'DELETION_PENDING' WHERE id = ?", (device.device_id,))
    contract.assert_error(issue(bclient, home.session, device.device_id), 404, "NOT_FOUND")
    contract.assert_error(listing(bclient, home.session, device.device_id), 404, "NOT_FOUND")
    contract.assert_error(read(bclient, home.session, command_id), 404, "NOT_FOUND")
    assert count(db) == 1


@pytest.mark.parametrize("action", [revoke, remove])
def test_a_revoked_or_removed_device_is_a_conflict(
    bclient: TestClient,
    home: Household,
    *,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
    action: Any,
) -> None:
    assert action(bclient, home, device.device_id).status_code in {200, 204}
    contract.assert_error(issue(bclient, home.session, device.device_id), 409, "CONFLICT")
    assert (count(db), audited(db)) == (0, 0)


@pytest.mark.parametrize(
    "body",
    [
        {"type": "LOCK_NOW"},
        {"type": "GRANT_15_MIN"},
        {},
        {"type": "LOCK", "minutes": 15},
        {"type": "GRANT_EXTRA_TIME", "grant_minutes": 30},
    ],
)
def test_an_unknown_type_or_an_extra_field_is_refused(
    bclient: TestClient,
    home: Household,
    *,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
    body: dict[str, Any],
) -> None:
    contract.assert_error(
        issue(bclient, home.session, device.device_id, body=body), 422, "VALIDATION_FAILED"
    )
    assert count(db) == 0


def test_the_csrf_token_is_required(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    contract.assert_error(
        issue(bclient, home.session, device.device_id, csrf=False), 403, "CSRF_FAILED"
    )
    assert count(db) == 0


def test_an_administrator_is_refused_on_all_three_routes(
    bclient: TestClient, home: Household, admin: Any, device: EnrolledDevice, contract: Any
) -> None:
    command_id = issue(bclient, home.session, device.device_id).json()["id"]
    contract.assert_error(issue(bclient, admin, device.device_id), 403, "ROLE_NOT_PERMITTED")
    contract.assert_error(listing(bclient, admin, device.device_id), 403, "ROLE_NOT_PERMITTED")
    contract.assert_error(read(bclient, admin, command_id), 403, "ROLE_NOT_PERMITTED")


def test_without_a_client_address_nothing_is_created(
    business_app: Any,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await business_app(scope, receive, send)

    no_address = TestClient(no_peer, base_url="https://testserver", raise_server_exceptions=False)
    for _ in range(11):
        contract.assert_error(
            issue(no_address, home.session, device.device_id), 503, "CLIENT_ADDRESS_UNAVAILABLE"
        )
    assert (count(db), audited(db)) == (0, 0)
    seq = db.execute(
        "SELECT command_seq FROM devices WHERE id = ?", (device.device_id,)
    ).fetchone()[0]
    assert seq == 0


# ----------------------------------------------------------------------------- rate limit
@pytest.mark.req("FR-118")
def test_the_11th_command_within_60_seconds_is_rate_limited(
    bclient: TestClient,
    home: Household,
    *,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    contract: Any,
) -> None:
    other = enroll_new(bclient, home, fingerprint="fp-0123456789abcdef-other-pc")
    for _ in range(10):
        assert issue(bclient, home.session, device.device_id, "GRANT_EXTRA_TIME").status_code == 201
        fake_clock.advance(seconds=2)
    refused = issue(bclient, home.session, device.device_id)
    contract.assert_error(refused, 429, "RATE_LIMITED")
    assert int(refused.headers["Retry-After"]) == 60 - 20
    assert count(db, device.device_id) == 10
    assert issue(bclient, home.session, other.device_id).status_code == 201  # per device
    fake_clock.advance(seconds=41)  # the first hit has left the window
    assert issue(bclient, home.session, device.device_id).status_code == 201


@pytest.mark.req("FR-118")
def test_refused_requests_and_replays_do_not_count(
    bclient: TestClient, home: Household, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    key = str(uuid.uuid4())
    assert issue(bclient, home.session, device.device_id, key=key).status_code == 201
    for _ in range(5):
        assert issue(bclient, home.session, device.device_id, key=key).status_code == 200
        assert issue(bclient, home.session, device.device_id, body={"type": "X"}).status_code == 422
    for _ in range(9):
        assert issue(bclient, home.session, device.device_id, "GRANT_EXTRA_TIME").status_code == 201
    assert issue(bclient, home.session, device.device_id).status_code == 429
    assert count(db, device.device_id) == 10


# ----------------------------------------------------------------------------- idempotency
@pytest.mark.req("FR-056")
def test_an_idempotent_replay_returns_the_same_command(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    key = str(uuid.uuid4())
    first = contract.assert_matches(
        issue(bclient, home.session, device.device_id, key=key), "Command", 201
    )
    again = issue(bclient, home.session, device.device_id, key=key)
    replay = contract.assert_matches(again, "Command", 200)
    assert again.headers["Idempotent-Replayed"] == "true"
    assert replay["id"] == first["id"]
    assert (count(db), audited(db)) == (1, 1)
    contract.assert_error(
        issue(bclient, home.session, device.device_id, "UNLOCK", key=key),
        422,
        "IDEMPOTENCY_KEY_REUSED",
    )
    other = enroll_new(bclient, home, fingerprint="fp-0123456789abcdef-other-pc")
    contract.assert_error(
        issue(bclient, home.session, other.device_id, key=key), 422, "IDEMPOTENCY_KEY_REUSED"
    )
    assert count(db) == 1


# ----------------------------------------------------------------------------- list and read
def test_the_list_is_newest_first_with_a_cursor(
    bclient: TestClient,
    home: Household,
    *,
    neighbour: Household,
    device: EnrolledDevice,
    fake_clock: FakeClock,
    contract: Any,
) -> None:
    ids = []
    for kind in ("LOCK", "GRANT_EXTRA_TIME", "UNLOCK"):
        ids.append(issue(bclient, home.session, device.device_id, kind).json()["id"])
        fake_clock.advance(seconds=1)
    page = contract.assert_matches(
        listing(bclient, home.session, device.device_id, limit=2), "CommandPage", 200
    )
    assert [c["id"] for c in page["items"]] == [ids[2], ids[1]]
    assert page["next_cursor"] is not None
    rest = listing(
        bclient, home.session, device.device_id, limit=2, cursor=page["next_cursor"]
    ).json()
    assert ([c["id"] for c in rest["items"]], rest["next_cursor"]) == ([ids[0]], None)
    contract.assert_error(listing(bclient, neighbour.session, device.device_id), 404, "NOT_FOUND")


def test_a_read_shows_the_command_and_its_supersession(
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    device: EnrolledDevice,
    contract: Any,
) -> None:
    lock = issue(bclient, home.session, device.device_id).json()
    unlock = issue(bclient, home.session, device.device_id, "UNLOCK").json()
    old = contract.assert_matches(read(bclient, home.session, lock["id"]), "Command", 200)
    assert (old["status"], old["completed_at"]) == ("SUPERSEDED", START.strftime(ISO))
    assert read(bclient, home.session, unlock["id"]).json()["status"] == "PENDING"
    contract.assert_error(read(bclient, neighbour.session, lock["id"]), 404, "NOT_FOUND")
    contract.assert_error(read(bclient, home.session, str(uuid.uuid4())), 404, "NOT_FOUND")


def test_reads_show_an_overdue_command_as_expired(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    fake_clock: FakeClock,
    contract: Any,
) -> None:
    lock = issue(bclient, home.session, device.device_id).json()
    fake_clock.advance(minutes=10)
    body = contract.assert_matches(read(bclient, home.session, lock["id"]), "Command", 200)
    expires = (START + dt.timedelta(minutes=10)).strftime(ISO)
    assert (body["status"], body["completed_at"]) == ("EXPIRED", expires)
    listed = listing(bclient, home.session, device.device_id).json()["items"]
    assert [c["status"] for c in listed] == ["EXPIRED"]
