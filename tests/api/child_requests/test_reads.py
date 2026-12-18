"""The read routes (task T434; FR-066, FR-067, FR-135; Contract Pack v1.8.0
``listChildRequests``, ``getChildRequest``, ``childViewListRequests``; research R-102; analysis H2).

- the parent's list of one child, newest first, filtered by the **derived** status (a pending
  request at 30 days is listed as ``EXPIRED``, ``decided_at = created_at + 30 d``, before the
  job has run); ``limit`` 1 - 100; an opaque cursor across pages with no duplicates;
- one request by id; the child view's list holds the token's child's requests from every device
  and no other child's; ``grant_command`` is null until a decision;
- 404 for another household's child or request and for a deleted child (the owner's 200 is the
  positive control); 403 for an administrator session.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import Session
from tests.acceptance.test_q13_q19_privacy import delete_child
from tests.acceptance.test_q15_requests import (
    agent_with_view,
    child_list,
    get_request,
    parent_list,
    submitted,
)
from tests.api.child_requests.conftest import insert_request
from tests.api.conftest import Contract
from tests.api.devices.conftest import Household

pytestmark = [pytest.mark.api, pytest.mark.req("FR-066", "FR-067", "FR-135")]

DAY_30 = dt.timedelta(days=30)


def ids(page: dict[str, Any]) -> list[str]:
    return [item["id"] for item in page["items"]]


def stamp(value: dt.datetime) -> str:
    utc = value.astimezone(dt.UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


# ----------------------------------------------------------------------------- the parent's list
def test_the_parent_lists_a_childs_requests_newest_first(
    bclient: TestClient, home: Household, fake_clock: FakeClock, contract: type[Contract]
) -> None:
    _, child = agent_with_view(bclient, home)
    made = []
    for kind, domain in (("ADDITIONAL_TIME", None), ("BLOCKED_SITE", "youtube.com"),
                         ("ADDITIONAL_TIME", None)):  # fmt: skip
        made.append(submitted(bclient, child, kind, domain=domain)["id"])
        fake_clock.advance(seconds=1)
    page = contract.assert_matches(parent_list(bclient, home), "ChildRequestPage", 200)
    assert ids(page) == made[::-1]
    assert page["next_cursor"] is None
    assert all(item["grant_command"] is None for item in page["items"])


def test_the_status_filter_uses_the_derived_status(
    bclient: TestClient, home: Household, db: sqlite3.Connection, fake_clock: FakeClock,
    contract: type[Contract],
) -> None:  # fmt: skip
    agent, child = agent_with_view(bclient, home)
    now = fake_clock.now()
    overdue = insert_request(db, child_id=home.child_id, device_id=agent.device_id,
                             created_at=now - DAY_30)  # fmt: skip
    rejected = insert_request(db, child_id=home.child_id, device_id=agent.device_id,
                              created_at=now - dt.timedelta(days=2), status="REJECTED")  # fmt: skip
    live = submitted(bclient, child, "ADDITIONAL_TIME")["id"]
    expected = {"PENDING": [live], "EXPIRED": [overdue], "REJECTED": [rejected], "APPROVED": []}
    for status, wanted in expected.items():
        page = contract.assert_matches(
            parent_list(bclient, home, status=status), "ChildRequestPage", 200
        )
        assert ids(page) == wanted, status
        assert {item["status"] for item in page["items"]} <= {status}
    shown = next(i for i in parent_list(bclient, home).json()["items"] if i["id"] == overdue)
    assert (shown["status"], shown["decided_at"]) == ("EXPIRED", stamp(now))
    assert (
        db.execute("SELECT status FROM child_requests WHERE id = ?", (overdue,)).fetchone()[0]
        == "PENDING"
    )  # derived on read; the job persists it


def test_the_cursor_pages_without_duplicates(
    bclient: TestClient, home: Household, db: sqlite3.Connection, fake_clock: FakeClock,
    contract: type[Contract],
) -> None:  # fmt: skip
    agent, _ = agent_with_view(bclient, home)
    now = fake_clock.now()
    made = [
        insert_request(
            db,
            child_id=home.child_id,
            device_id=agent.device_id,
            created_at=now - dt.timedelta(minutes=n % 3),
            status="REJECTED",
        )
        for n in range(7)
    ]
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 3, **({"cursor": cursor} if cursor else {})}
        page = contract.assert_matches(
            parent_list(bclient, home, **params), "ChildRequestPage", 200
        )
        assert len(page["items"]) <= 3
        seen += ids(page)
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == sorted(made)
    assert len(seen) == len(set(seen))


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"cursor": "not-a-cursor"},
                                    {"status": "OPEN"}])  # fmt: skip
def test_bad_list_parameters_are_refused(
    bclient: TestClient, home: Household, contract: type[Contract], params: dict[str, Any]
) -> None:
    assert parent_list(bclient, home).status_code == 200  # positive control
    code = "INVALID_CURSOR" if "cursor" in params else "VALIDATION_FAILED"
    contract.assert_error(parent_list(bclient, home, **params), 422, code)


# ----------------------------------------------------------------------------- one request
def test_the_parent_reads_one_request(
    bclient: TestClient, home: Household, contract: type[Contract]
) -> None:
    _, child = agent_with_view(bclient, home)
    made = submitted(bclient, child, "BLOCKED_SITE", domain="m.youtube.com")
    body = contract.assert_matches(get_request(bclient, home, made["id"]), "ChildRequest", 200)
    assert body == made


# ----------------------------------------------------------------------------- the child's list
def test_the_child_view_lists_its_childs_requests_from_every_device(
    bclient: TestClient, home: Household, neighbour: Household, contract: type[Contract]
) -> None:
    _, first = agent_with_view(bclient, home)
    _, second = agent_with_view(bclient, home)
    _, other = agent_with_view(bclient, neighbour)
    mine = {submitted(bclient, first, "ADDITIONAL_TIME")["id"],
            submitted(bclient, second, "BLOCKED_SITE", domain="youtube.com")["id"]}  # fmt: skip
    theirs = submitted(bclient, other, "ADDITIONAL_TIME")["id"]
    for view in (first, second):
        page = contract.assert_matches(child_list(bclient, view), "ChildRequestPage", 200)
        assert set(ids(page)) == mine
    assert ids(child_list(bclient, other).json()) == [theirs]


# ----------------------------------------------------------------------------- refusals
def test_another_households_child_or_request_is_not_found(
    bclient: TestClient, home: Household, neighbour: Household, contract: type[Contract]
) -> None:
    _, child = agent_with_view(bclient, home)
    made = submitted(bclient, child, "ADDITIONAL_TIME")["id"]
    assert get_request(bclient, home, made).status_code == 200  # the owner's positive control
    assert parent_list(bclient, home).status_code == 200
    contract.assert_error(get_request(bclient, neighbour, made), 404, "NOT_FOUND")
    stranger = Household(session=neighbour.session, child_id=home.child_id)
    contract.assert_error(parent_list(bclient, stranger), 404, "NOT_FOUND")


def test_a_deleted_childs_requests_are_not_found(
    bclient: TestClient, home: Household, contract: type[Contract]
) -> None:
    _, child = agent_with_view(bclient, home)
    made = submitted(bclient, child, "ADDITIONAL_TIME")["id"]
    assert get_request(bclient, home, made).status_code == 200  # positive control
    assert parent_list(bclient, home).status_code == 200
    assert delete_child(bclient, home).status_code == 202
    contract.assert_error(get_request(bclient, home, made), 404, "NOT_FOUND")
    contract.assert_error(parent_list(bclient, home), 404, "NOT_FOUND")


def test_an_administrator_session_is_refused(
    bclient: TestClient, home: Household, admin: Session, contract: type[Contract]
) -> None:
    _, child = agent_with_view(bclient, home)
    made = submitted(bclient, child, "ADDITIONAL_TIME")["id"]
    as_admin = Household(session=admin, child_id=home.child_id)
    contract.assert_error(parent_list(bclient, as_admin), 403, "ROLE_NOT_PERMITTED")
    contract.assert_error(get_request(bclient, as_admin, made), 403, "ROLE_NOT_PERMITTED")
