"""Child requests in a child deletion and an activity-data deletion (task T439; FR-079a, FR-137;
research R-26, R-92, R-101).

- a child deletion makes every request route 404 at once (regression of T208 and T437);
- ``privacy_deletions`` deletes the child's requests in chunks, before the devices' commands,
  so no grant is left naming a deleted request; another household's requests stay;
- an activity-data deletion keeps every request (R-26; regression);
- once the requests are gone they no longer hold the device purge.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.child_requests.public import RequestReferences
from ogk.modules.privacy.application import server_deletion
from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.acceptance.test_q13_q19_privacy import accepted, delete_child
from tests.acceptance.test_q15_requests import (
    agent_with_view,
    decide,
    get_request,
    parent_list,
    submitted,
)
from tests.api.child_requests.conftest import insert_request
from tests.api.devices.conftest import Household

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-079a", "FR-137", "SC-039")]

JOB = "privacy_deletions"


def requests_of(db: sqlite3.Connection, child_id: str) -> int:
    query = "SELECT count(*) FROM child_requests WHERE child_id = ?"
    return int(db.execute(query, (child_id,)).fetchone()[0])


def run(app: Any) -> None:
    assert app.state.container.jobs.run_once(JOB)


def test_a_child_deletion_hides_every_request_at_once(bclient: TestClient, home: Household) -> None:
    _, child = agent_with_view(bclient, home)
    pending = submitted(bclient, child, "ADDITIONAL_TIME")
    decided = submitted(bclient, child, "BLOCKED_SITE", domain="youtube.com")
    assert decide(bclient, home, decided["id"], "reject").status_code == 200
    assert get_request(bclient, home, pending["id"]).status_code == 200  # positive control
    assert delete_child(bclient, home).status_code == 202
    for request_id in (pending["id"], decided["id"]):
        assert get_request(bclient, home, request_id).status_code == 404
    assert parent_list(bclient, home).status_code == 404
    for decision in ("approve", "reject"):
        assert decide(bclient, home, pending["id"], decision).status_code == 404


def test_the_job_deletes_the_childs_requests_in_chunks(
    business_app: Any, bclient: TestClient, home: Household, neighbour: Household,
    *, db: sqlite3.Connection, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.setattr(server_deletion, "CHUNK", 2)
    agent, child = agent_with_view(bclient, home)
    approved = submitted(bclient, child, "ADDITIONAL_TIME")
    assert decide(bclient, home, approved["id"], "approve").status_code == 200  # with a grant
    for _ in range(4):
        insert_request(db, child_id=home.child_id, device_id=agent.device_id,
                       created_at=fake_clock.now(), status="REJECTED")  # fmt: skip
    _, other = agent_with_view(bclient, neighbour)
    theirs = submitted(bclient, other, "ADDITIONAL_TIME")["id"]
    assert delete_child(bclient, home).status_code == 202
    assert requests_of(db, home.child_id) == 5
    run(business_app)
    assert requests_of(db, home.child_id) == 0
    assert requests_of(db, neighbour.child_id) == 1
    assert get_request(bclient, neighbour, theirs).status_code == 200
    dangling = (
        "SELECT count(*) FROM remote_commands WHERE child_request_id IS NOT NULL"
        " AND child_request_id NOT IN (SELECT id FROM child_requests)"
    )
    assert db.execute(dangling).fetchone()[0] == 0
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.req("FR-063")
def test_a_resolved_blocked_app_request_goes_with_the_child(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    """A ``BLOCKED_APP`` row (with its ``executable``) is deleted with the child like every other
    request type (Contract Pack v1.10.0): the route 404s at once and the job removes the row."""
    _, child = agent_with_view(bclient, home)
    report = bclient.post(
        f"{API}/child-view/requests",
        json={"type": "BLOCKED_APP", "executable": "scratch.exe"},
        headers=child,
    )
    assert report.status_code == 201, report.text
    request_id = report.json()["id"]
    assert decide(bclient, home, request_id, "reject").status_code == 200
    assert get_request(bclient, home, request_id).status_code == 200  # positive control
    assert delete_child(bclient, home).status_code == 202
    assert get_request(bclient, home, request_id).status_code == 404
    run(business_app)
    assert requests_of(db, home.child_id) == 0
    executables = "SELECT count(*) FROM child_requests WHERE executable IS NOT NULL"
    assert db.execute(executables).fetchone()[0] == 0


def test_an_activity_deletion_keeps_every_request(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    _, child = agent_with_view(bclient, home)
    submitted(bclient, child, "ADDITIONAL_TIME")
    rejected = submitted(bclient, child, "BLOCKED_SITE", domain="youtube.com")
    assert decide(bclient, home, rejected["id"], "reject").status_code == 200
    accepted(bclient, home)
    run(business_app)
    assert requests_of(db, home.child_id) == 2


def test_once_the_requests_are_gone_they_no_longer_hold_the_device_purge(
    business_app: Any, bclient: TestClient, home: Household
) -> None:
    agent, child = agent_with_view(bclient, home)
    submitted(bclient, child, "ADDITIONAL_TIME")
    assert delete_child(bclient, home).status_code == 202
    uow = business_app.state.container.uow
    device_id = uuid.UUID(agent.device_id)

    def held() -> bool:
        return bool(uow.run(lambda u: RequestReferences().has_references(u, device_id)))

    assert held()  # positive control: the request names the device
    run(business_app)
    assert not held()
