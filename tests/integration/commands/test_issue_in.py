"""``ChildRequestGrants.issue_in``: the US6 issue step inside the caller's unit of work (task
T435; FR-065, FR-115; research R-100; data-model.md ``remote_commands.child_request_id``).

- inside the caller's transaction it creates one ``GRANT_EXTRA_TIME`` (15 minutes, expiring at
  the child's next local midnight) with origin ``CHILD_REQUEST`` and the request's id, and one
  ``COMMAND_ISSUED`` household record; the agent is told only after the commit;
- the caller's rollback leaves nothing and delivers nothing;
- a revoked, removed or ``DELETION_PENDING`` device raises ``Conflict`` and writes nothing;
- the US6 per-device limit does not count it;
- the command response shows the stored ``child_request_id`` (a parent's command: null).
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.shared.domain.errors import Conflict
from ogk.shared.domain.value_objects import ParentScope
from tests._support.accounts import API
from tests.acceptance.test_q13_q19_privacy import delete_child
from tests.api.child_requests.conftest import insert_request
from tests.api.devices.conftest import EnrolledDevice, Household, enroll_new, remove, revoke
from tests.integration.commands.conftest import command_row, issue_direct, parent_audit

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-065", "FR-115")]


class Recording:
    def __init__(self) -> None:
        self.delivered: list[Any] = []

    def deliver(self, command: Any) -> None:
        self.delivered.append(command)

    def cancelled(self, device_id: uuid.UUID, command_ids: Any) -> None:
        return None


class Abort(Exception):
    pass


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


@pytest.fixture
def recording(business_app: Any) -> Recording:
    notifier = Recording()
    business_app.state.container.business.commands.ctx.notifier = notifier
    return notifier


def request_for(db: sqlite3.Connection, home: Household, device: EnrolledDevice,
                clock: FakeClock) -> str:  # fmt: skip
    return insert_request(db, child_id=home.child_id, device_id=device.device_id,
                          created_at=clock.now() - dt.timedelta(minutes=1))  # fmt: skip


def grant_in(app: Any, home: Household, device_id: str, request_id: str, *,
             abort: bool = False) -> Any:  # fmt: skip
    container = app.state.container
    grants = container.business.commands.child_request_grants

    def work(uow: Any) -> Any:
        command = grants.issue_in(
            uow,
            ParentScope(home.session.user_id),
            parent_audit(home),
            uuid.UUID(device_id),
            uuid.UUID(request_id),
        )
        if abort:
            raise Abort
        return command

    return container.uow.run(work)


def grants(db: sqlite3.Connection, device_id: str) -> int:
    query = "SELECT count(*) FROM remote_commands WHERE device_id = ? AND origin = 'CHILD_REQUEST'"
    return int(db.execute(query, (device_id,)).fetchone()[0])


def issued_records(db: sqlite3.Connection) -> int:
    query = "SELECT count(*) FROM household_audit_records WHERE action = 'COMMAND_ISSUED'"
    return int(db.execute(query).fetchone()[0])


# ----------------------------------------------------------------------------- the grant
def test_the_grant_is_written_in_the_callers_transaction_and_delivered_after_commit(
    business_app: Any, home: Household, *, device: EnrolledDevice, db: sqlite3.Connection,
    fake_clock: FakeClock, recording: Recording,
) -> None:  # fmt: skip
    request_id = request_for(db, home, device, fake_clock)
    command = grant_in(business_app, home, device.device_id, request_id)
    row = command_row(db, command.id)
    assert (row["type"], row["grant_minutes"], row["origin"], row["status"]) == (
        "GRANT_EXTRA_TIME", 15, "CHILD_REQUEST", "PENDING",
    )  # fmt: skip
    assert row["child_request_id"] == request_id
    assert row["issued_by_user_id"] == str(home.session.user_id)
    (zone_name,) = db.execute(
        "SELECT time_zone FROM children WHERE id = ?", (home.child_id,)
    ).fetchone()
    zone = ZoneInfo(zone_name)
    tomorrow = fake_clock.now().astimezone(zone).date() + dt.timedelta(days=1)
    assert command.expires_at == dt.datetime.combine(tomorrow, dt.time(0), tzinfo=zone)
    assert command.child_request_id == uuid.UUID(request_id)
    records = db.execute(
        "SELECT new_value FROM household_audit_records WHERE action = 'COMMAND_ISSUED'"
    ).fetchall()
    assert len(records) == 1
    assert [c.id for c in recording.delivered] == [command.id]


def test_the_callers_rollback_leaves_nothing_and_delivers_nothing(
    business_app: Any, home: Household, *, device: EnrolledDevice, db: sqlite3.Connection,
    fake_clock: FakeClock, recording: Recording,
) -> None:  # fmt: skip
    request_id = request_for(db, home, device, fake_clock)
    seq = db.execute("SELECT command_seq FROM devices WHERE id = ?", (device.device_id,)).fetchone()
    with pytest.raises(Abort):
        grant_in(business_app, home, device.device_id, request_id, abort=True)
    assert grants(db, device.device_id) == 0
    assert issued_records(db) == 0
    assert recording.delivered == []
    after = db.execute("SELECT command_seq FROM devices WHERE id = ?", (device.device_id,))
    assert after.fetchone()[0] == seq[0]
    grant_in(business_app, home, device.device_id, request_id)  # positive control
    assert grants(db, device.device_id) == 1


@pytest.mark.parametrize("change", ["revoke", "remove", "delete_child"])
def test_an_inactive_device_is_a_conflict_and_nothing_is_written(
    business_app: Any, bclient: TestClient, home: Household, *, device: EnrolledDevice,
    db: sqlite3.Connection, fake_clock: FakeClock, recording: Recording, change: str,
) -> None:  # fmt: skip
    request_id = request_for(db, home, device, fake_clock)
    if change == "revoke":
        assert revoke(bclient, home, device.device_id).status_code == 200
    elif change == "remove":
        assert remove(bclient, home, device.device_id).status_code in (200, 204)
    else:
        assert delete_child(bclient, home).status_code == 202  # the device is DELETION_PENDING
    before = issued_records(db)
    with pytest.raises(Conflict):
        grant_in(business_app, home, device.device_id, request_id)
    assert grants(db, device.device_id) == 0
    assert issued_records(db) == before
    assert recording.delivered == []


def test_grants_are_not_counted_by_the_per_device_limit(
    business_app: Any, home: Household, *, device: EnrolledDevice, db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:  # fmt: skip
    for _ in range(10):
        grant_in(business_app, home, device.device_id, request_for(db, home, device, fake_clock))
    assert grants(db, device.device_id) == 10
    issued = issue_direct(business_app, home, device.device_id, "LOCK")  # the limit's first hit
    assert issued.command.type == "LOCK"


# ----------------------------------------------------------------------------- the response
def test_the_command_response_shows_the_stored_request_id(
    business_app: Any, bclient: TestClient, home: Household, *, device: EnrolledDevice,
    db: sqlite3.Connection, fake_clock: FakeClock,
) -> None:  # fmt: skip
    request_id = request_for(db, home, device, fake_clock)
    grant = grant_in(business_app, home, device.device_id, request_id)
    shown = bclient.get(f"{API}/commands/{grant.id}", headers=home.session.headers())
    assert shown.status_code == 200, shown.text
    assert (shown.json()["origin"], shown.json()["child_request_id"]) == (
        "CHILD_REQUEST", request_id,
    )  # fmt: skip
    lock = issue_direct(business_app, home, device.device_id, "LOCK").command
    body = bclient.get(f"{API}/commands/{lock.id}", headers=home.session.headers()).json()
    assert (body["origin"], body["child_request_id"]) == ("PARENT", None)
