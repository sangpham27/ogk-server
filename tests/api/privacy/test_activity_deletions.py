"""Request, list and read activity-data deletions (tasks T178, T188, T189; FR-079, FR-080,
FR-126, FR-128, FR-129; spec US8.2 - US8.4; research R-89, R-93; Contract Pack v1.7.0
``requestActivityDeletion``, ``listActivityDeletions``, ``getActivityDeletion``).

The client address is required first (503, nothing written). Then the child must be this
household's (404). One transaction writes the request, its tombstone, one instruction per device
of the child (ACTIVE → ``PENDING``; REVOKED or REMOVED → ``UNCONFIRMABLE``) and one
``ACTIVITY_DELETION_REQUESTED`` household record holding identifiers and the range only. After
the commit, and before the ``202``, one journal line is written and its sequence stored on the
request and in ``deletion_journal_state``. A deleted child's 404 is tested with child deletion
(T266).
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    audit_entries,
    enroll_new,
    remove,
    revoke,
)
from tests.api.privacy.conftest import (
    count,
    journal_lines,
    list_deletions,
    read_deletion,
    request_deletion,
)
from tests.conftest import START

pytestmark = [
    pytest.mark.api,
    pytest.mark.req("FR-079", "FR-080", "FR-126", "FR-128", "FR-129"),
]

ISO = "%Y-%m-%dT%H:%M:%S.000Z"
NOW = START.strftime(ISO)
TABLES = (
    "data_deletion_requests",
    "deletion_tombstones",
    "device_deletion_instructions",
)


def stamp(value: dt.datetime) -> str:
    return value.strftime(ISO)


def nothing_written(db: sqlite3.Connection, app: Any) -> bool:
    return (
        all(count(db, table) == 0 for table in TABLES)
        and not audit_entries(db, "ACTIVITY_DELETION_REQUESTED")
        and journal_lines(app) == []
    )


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


# ----------------------------------------------------------------------------- request
def test_all_data_is_accepted_with_one_entry_per_device(
    bclient: TestClient, home: Household, device: EnrolledDevice, contract: Any
) -> None:
    revoked = enroll_new(bclient, home, fingerprint="fp-0123456789abcdef-revoked-pc")
    removed = enroll_new(bclient, home, fingerprint="fp-0123456789abcdef-removed-pc")
    assert revoke(bclient, home, revoked.device_id).status_code == 200
    assert remove(bclient, home, removed.device_id).status_code in {200, 204}
    body = contract.assert_matches(
        request_deletion(bclient, home.session, home.child_id), "DeletionRequest", 202
    )
    assert body["child_id"] == home.child_id
    assert (body["range_start"], body["range_end"]) == (None, None)
    assert (body["server_status"], body["server_completed_at"]) == ("IN_PROGRESS", None)
    assert body["created_at"] == NOW
    by_device = {d["device_id"]: (d["status"], d["confirmed_at"]) for d in body["devices"]}
    assert by_device == {
        device.device_id: ("PENDING", None),
        revoked.device_id: ("UNCONFIRMABLE", None),
        removed.device_id: ("UNCONFIRMABLE", None),
    }


def test_one_transaction_writes_the_request_tombstone_instructions_and_audit(
    bclient: TestClient, home: Household, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    deletion_id = request_deletion(bclient, home.session, home.child_id).json()["id"]
    request = db.execute(
        "SELECT scope, child_id, range_start, range_end, server_status, created_at"
        " FROM data_deletion_requests WHERE id = ?",
        (deletion_id,),
    ).fetchone()
    assert request[:5] == ("ACTIVITY", home.child_id, None, None, "IN_PROGRESS")
    assert dt.datetime.fromisoformat(request[5]) == START
    tombstone = db.execute(
        "SELECT child_id, range_start, range_end, end_local_date, end_day_cleared_at"
        " FROM deletion_tombstones WHERE deletion_request_id = ?",
        (deletion_id,),
    ).fetchone()
    # START is 08:00 UTC on 29 November = 09:00 in Berlin (the child's zone).
    assert (tombstone[0], tombstone[1], tombstone[3], tombstone[4]) == (
        home.child_id,
        None,
        "2026-11-29",
        None,
    )
    assert dt.datetime.fromisoformat(tombstone[2]) == START  # all data ends now
    instructions = db.execute(
        "SELECT device_id, status, closed_at FROM device_deletion_instructions"
        " WHERE deletion_request_id = ?",
        (deletion_id,),
    ).fetchall()
    assert instructions == [(device.device_id, "PENDING", None)]
    (record,) = audit_entries(db, "ACTIVITY_DELETION_REQUESTED")
    assert (record["actor_type"], record["target_type"], record["target_id"]) == (
        "PARENT",
        "CHILD",
        home.child_id,
    )
    assert record["source_ip_enc"] is not None
    assert record["previous_value"] is None
    assert json.loads(record["new_value"]) == {
        "deletion_request_id": deletion_id,
        "range_start": None,
        "range_end": None,
    }


def test_a_range_is_kept_and_the_tombstone_ends_with_it(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    start, end = START - dt.timedelta(days=3), START - dt.timedelta(days=1, hours=9)
    body = contract.assert_matches(
        request_deletion(
            bclient,
            home.session,
            home.child_id,
            {"range_start": stamp(start), "range_end": stamp(end)},
        ),
        "DeletionRequest",
        202,
    )
    assert (body["range_start"], body["range_end"]) == (stamp(start), stamp(end))
    assert body["devices"] == []  # no device yet: nothing to tell
    row = db.execute(
        "SELECT range_start, range_end, end_local_date FROM deletion_tombstones"
    ).fetchone()
    assert (dt.datetime.fromisoformat(row[0]), dt.datetime.fromisoformat(row[1])) == (start, end)
    assert row[2] == "2026-11-28"  # 23:00 UTC on the 27th is 00:00 on the 28th in Berlin
    (record,) = audit_entries(db, "ACTIVITY_DELETION_REQUESTED")
    assert json.loads(record["new_value"]) == {
        "deletion_request_id": body["id"],
        "range_start": stamp(start),
        "range_end": stamp(end),
    }


def test_an_end_alone_deletes_from_the_beginning(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    end = START - dt.timedelta(days=1)
    body = contract.assert_matches(
        request_deletion(bclient, home.session, home.child_id, {"range_end": stamp(end)}),
        "DeletionRequest",
        202,
    )
    assert (body["range_start"], body["range_end"]) == (None, stamp(end))
    assert db.execute("SELECT range_start FROM deletion_tombstones").fetchone() == (None,)


def test_the_journal_line_is_written_before_the_answer(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    first = request_deletion(bclient, home.session, home.child_id).json()["id"]
    second = request_deletion(bclient, home.session, home.child_id).json()["id"]
    lines = journal_lines(business_app)
    assert [(line["seq"], line["deletion_request_id"]) for line in lines] == [
        (1, first),
        (2, second),
    ]
    assert lines[0]["scope"] == "ACTIVITY"
    assert lines[0]["child_id"] == home.child_id
    assert lines[0]["end_local_date"] == "2026-11-29"
    stored = dict(db.execute("SELECT id, journal_seq FROM data_deletion_requests").fetchall())
    assert stored == {first: 1, second: 2}
    assert db.execute("SELECT applied_seq FROM deletion_journal_state").fetchone() == (2,)


# ----------------------------------------------------------------------------- refusals
@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"range_start": "2026-11-28T08:00:00.000Z", "range_end": "2026-11-27T08:00:00.000Z"},
         "range_start"),
        ({"range_start": "2026-11-28T08:00:00.000Z", "range_end": "2026-11-28T08:00:00.000Z"},
         "range_start"),
        ({"range_end": "2026-11-29T08:05:01.000Z"}, "range_end"),  # beyond the clock skew
        ({"range_start": "2026-11-29T08:01:00.000Z"}, "range_start"),  # starts after now
        ({"range_end": "yesterday"}, "range_end"),
        ({"range_end": "2026-11-28T08:00:00"}, "range_end"),  # no offset
        ({"scope": "ACTIVITY"}, "scope"),  # an extra field
    ],
)  # fmt: skip
def test_a_range_the_contract_forbids_is_422_and_nothing_is_written(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    db: sqlite3.Connection,
    contract: Any,
    body: dict[str, Any],
    field: str,
) -> None:
    refused = request_deletion(bclient, home.session, home.child_id, body)
    contract.assert_error(refused, 422, "VALIDATION_FAILED")
    fields = {str(detail.get("field")) for detail in refused.json()["error"].get("details", [])}
    assert any(field in f for f in fields), fields
    for value in body.values():
        assert value not in refused.text  # field paths only, never values
    assert nothing_written(db, business_app)
    # Positive control: the owner's valid request on the same route.
    assert request_deletion(bclient, home.session, home.child_id).status_code == 202


def test_another_households_child_or_an_unknown_one_is_not_found(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    neighbour: Household,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    contract.assert_error(
        request_deletion(bclient, neighbour.session, home.child_id), 404, "NOT_FOUND"
    )
    contract.assert_error(
        request_deletion(bclient, home.session, str(uuid.uuid4())), 404, "NOT_FOUND"
    )
    contract.assert_error(
        list_deletions(bclient, neighbour.session, home.child_id), 404, "NOT_FOUND"
    )
    assert nothing_written(db, business_app)
    # Positive control: the owner.
    assert request_deletion(bclient, home.session, home.child_id).status_code == 202
    assert list_deletions(bclient, home.session, home.child_id).status_code == 200


def test_another_households_request_or_an_unknown_id_is_not_found(
    bclient: TestClient, home: Household, neighbour: Household, contract: Any
) -> None:
    mine = request_deletion(bclient, home.session, home.child_id).json()["id"]
    assert read_deletion(bclient, home.session, mine).status_code == 200  # positive control
    contract.assert_error(read_deletion(bclient, neighbour.session, mine), 404, "NOT_FOUND")
    unknown = str(uuid.uuid4())
    contract.assert_error(read_deletion(bclient, home.session, unknown), 404, "NOT_FOUND")


def test_an_administrator_is_refused_on_all_three_routes(
    bclient: TestClient, home: Household, admin: Any, contract: Any
) -> None:
    mine = request_deletion(bclient, home.session, home.child_id)
    assert mine.status_code == 202  # positive control
    contract.assert_error(
        request_deletion(bclient, admin, home.child_id), 403, "ROLE_NOT_PERMITTED"
    )
    contract.assert_error(list_deletions(bclient, admin, home.child_id), 403, "ROLE_NOT_PERMITTED")
    contract.assert_error(
        read_deletion(bclient, admin, mine.json()["id"]), 403, "ROLE_NOT_PERMITTED"
    )


def test_the_csrf_token_is_required(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    contract.assert_error(
        request_deletion(bclient, home.session, home.child_id, csrf=False), 403, "CSRF_FAILED"
    )
    assert nothing_written(db, business_app)
    assert request_deletion(bclient, home.session, home.child_id).status_code == 202


def test_without_a_client_address_nothing_is_written(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await business_app(scope, receive, send)

    no_address = TestClient(no_peer, base_url="https://testserver", raise_server_exceptions=False)
    contract.assert_error(
        request_deletion(no_address, home.session, home.child_id), 503, "CLIENT_ADDRESS_UNAVAILABLE"
    )
    assert nothing_written(db, business_app)
    assert request_deletion(bclient, home.session, home.child_id).status_code == 202


# ----------------------------------------------------------------------------- idempotency
def test_the_same_key_and_body_returns_the_same_request(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    key = str(uuid.uuid4())
    body = {"range_end": stamp(START - dt.timedelta(hours=1))}
    first = contract.assert_matches(
        request_deletion(bclient, home.session, home.child_id, body, key=key),
        "DeletionRequest",
        202,
    )
    again = request_deletion(bclient, home.session, home.child_id, body, key=key)
    replay = contract.assert_matches(again, "DeletionRequest", 200)
    assert again.headers["Idempotent-Replayed"] == "true"
    assert replay["id"] == first["id"]
    assert [count(db, t) for t in TABLES] == [1, 1, 1]
    assert len(audit_entries(db, "ACTIVITY_DELETION_REQUESTED")) == 1
    assert len(journal_lines(business_app)) == 1
    contract.assert_error(
        request_deletion(bclient, home.session, home.child_id, {}, key=key),
        422,
        "IDEMPOTENCY_KEY_REUSED",
    )
    assert count(db, "data_deletion_requests") == 1


# ----------------------------------------------------------------------------- list and read
def test_the_list_is_newest_first_with_a_cursor(
    bclient: TestClient, home: Household, fake_clock: FakeClock, contract: Any
) -> None:
    ids = []
    for _ in range(3):
        ids.append(request_deletion(bclient, home.session, home.child_id).json()["id"])
        fake_clock.advance(seconds=1)
    page = contract.assert_matches(
        list_deletions(bclient, home.session, home.child_id, limit=2), "DeletionRequestPage", 200
    )
    assert [r["id"] for r in page["items"]] == [ids[2], ids[1]]
    assert page["next_cursor"] is not None
    rest = list_deletions(
        bclient, home.session, home.child_id, limit=2, cursor=page["next_cursor"]
    ).json()
    assert ([r["id"] for r in rest["items"]], rest["next_cursor"]) == ([ids[0]], None)


def test_a_read_shows_the_per_device_status(
    bclient: TestClient, home: Household, device: EnrolledDevice, contract: Any
) -> None:
    deletion_id = request_deletion(bclient, home.session, home.child_id).json()["id"]
    body = contract.assert_matches(
        read_deletion(bclient, home.session, deletion_id), "DeletionRequest", 200
    )
    assert body["id"] == deletion_id
    assert [(d["device_id"], d["status"]) for d in body["devices"]] == [
        (device.device_id, "PENDING")
    ]
