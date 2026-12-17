"""Deciding one request at once, and failures inside the approval (task T204; FR-065, SC-011;
research R-100, P-2; analysis H2, M5).

- 5 concurrent approvals: one ``APPROVED``, exactly one grant, four 409;
- an approval and a rejection at once: one winner;
- an approval and the expiry job's update at once: one outcome. The job (T210) uses the
  complement of the decision's condition (``created_at <= now - 30 d``); its update is run here
  as written in research R-101, so the two conditions are tested against each other;
- a failure after each write of the approval transaction (the transition, the grant, the grant's
  record, the decision's record) leaves neither an approved request without its grant nor a
  grant without an approval. The failures come from test-only doubles bound on the one
  container (M5); the assertions do not change.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.acceptance.test_q15_requests import agent_with_view, decide, submitted
from tests.api.child_requests.conftest import ISO, insert_request
from tests.api.devices.conftest import Household, admin, home

__all__ = ["admin", "home"]

pytestmark = [pytest.mark.concurrency, pytest.mark.req("FR-065", "SC-011", "SC-037")]

DAY_30 = dt.timedelta(days=30)


class Injected(Exception):
    pass


def state(db_path: Path, request_id: str) -> tuple[str, int, int]:
    """The stored status, the grants that name the request, and the decision records."""
    with sqlite3.connect(db_path) as db:
        status = db.execute(
            "SELECT status FROM child_requests WHERE id = ?", (request_id,)
        ).fetchone()[0]
        grants = db.execute(
            "SELECT count(*) FROM remote_commands WHERE child_request_id = ?", (request_id,)
        ).fetchone()[0]
        records = db.execute(
            "SELECT count(*) FROM household_audit_records"
            " WHERE action IN ('CHILD_REQUEST_APPROVED', 'CHILD_REQUEST_REJECTED')"
        ).fetchone()[0]
    return str(status), int(grants), int(records)


def at_once(app: Any, calls: list[Callable[[TestClient], Any]]) -> list[Any]:
    start = threading.Barrier(len(calls))

    def run(call: Callable[[TestClient], Any]) -> Any:
        client = TestClient(app, base_url="https://testserver")
        start.wait()
        return call(client)

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(run, calls))


# ----------------------------------------------------------------------------- races
def test_five_approvals_at_once_give_one_grant(
    business_app: Any, bclient: TestClient, home: Household, migrated_db: Path
) -> None:
    _, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    answers = at_once(
        business_app, [lambda c: decide(c, home, request["id"], "approve") for _ in range(5)]
    )
    codes = sorted(r.status_code for r in answers)
    assert codes == [200, 409, 409, 409, 409]
    refused = {r.json()["error"]["code"] for r in answers if r.status_code == 409}
    assert refused == {"REQUEST_ALREADY_RESOLVED"}
    assert state(migrated_db, request["id"]) == ("APPROVED", 1, 1)


def test_an_approval_and_a_rejection_at_once_have_one_winner(
    business_app: Any, bclient: TestClient, home: Household, migrated_db: Path
) -> None:
    _, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    approve, reject = at_once(
        business_app,
        [
            lambda c: decide(c, home, request["id"], "approve"),
            lambda c: decide(c, home, request["id"], "reject"),
        ],
    )
    assert sorted((approve.status_code, reject.status_code)) == [200, 409]
    status, grants, records = state(migrated_db, request["id"])
    if approve.status_code == 200:
        assert (status, grants) == ("APPROVED", 1)
    else:
        assert (status, grants) == ("REJECTED", 0)
    assert records == 1


@pytest.mark.parametrize(("age", "winner"), [(DAY_30 - dt.timedelta(seconds=1), "APPROVED"),
                                              (DAY_30, "EXPIRED")])  # fmt: skip
def test_an_approval_and_the_expiry_update_at_once_have_one_outcome(
    business_app: Any, bclient: TestClient, home: Household, migrated_db: Path,
    fake_clock: FakeClock, *, age: dt.timedelta, winner: str,
) -> None:  # fmt: skip
    agent, _ = agent_with_view(bclient, home)
    with sqlite3.connect(migrated_db) as db:
        request_id = insert_request(db, child_id=home.child_id, device_id=agent.device_id,
                                    created_at=fake_clock.now() - age)  # fmt: skip
    cutoff = (fake_clock.now() - DAY_30).strftime(ISO)

    def expire(_: TestClient) -> int:
        """The job's update (research R-101), on its own connection."""
        with sqlite3.connect(migrated_db, timeout=10) as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                "UPDATE child_requests SET status = 'EXPIRED',"
                " decided_at = strftime('%Y-%m-%dT%H:%M:%fZ', created_at, '+30 days')"
                " WHERE status = 'PENDING' AND created_at <= ?",
                (cutoff,),
            ).rowcount
        return int(changed)

    approval, expired = at_once(
        business_app, [lambda c: decide(c, home, request_id, "approve"), expire]
    )
    status, grants, _ = state(migrated_db, request_id)
    assert status == winner
    if winner == "APPROVED":
        assert (approval.status_code, expired, grants) == (200, 0, 1)
    else:
        assert (approval.status_code, expired, grants) == (409, 1, 0)
        assert approval.json()["error"]["code"] == "REQUEST_EXPIRED"


# ----------------------------------------------------------------------------- failures
def fail_on(target: Any, name: str, when: Callable[..., bool] = lambda *a, **k: True) -> Any:
    """``target`` with ``name`` raising ``Injected`` when ``when(*args, **kwargs)`` holds."""
    real = getattr(target, name)

    def failing(*args: Any, **kwargs: Any) -> Any:
        if when(*args, **kwargs):
            raise Injected
        return real(*args, **kwargs)

    return failing


class Wrapped:
    """A repository whose ``name`` fails after the real write ran."""

    def __init__(self, inner: Any, name: str) -> None:
        self._inner, self._name = inner, name

    def __getattr__(self, attribute: str) -> Any:
        real = getattr(self._inner, attribute)
        if attribute != self._name:
            return real

        def after(*args: Any, **kwargs: Any) -> Any:
            real(*args, **kwargs)
            raise Injected

        return after


@pytest.mark.parametrize(
    "point", ["transition", "grant", "grant_record", "decision_record", "notifier"]
)
def test_a_failure_after_any_write_of_the_approval_leaves_nothing_half_done(
    business_app: Any, bclient: TestClient, home: Household, migrated_db: Path, point: str
) -> None:
    _, child = agent_with_view(bclient, home)
    request = submitted(bclient, child, "ADDITIONAL_TIME")
    business = business_app.state.container.business
    requests_ctx, commands_ctx = business.child_requests.ctx, business.commands.ctx
    saved = {
        "requests": requests_ctx.requests,
        "commands": commands_ctx.commands,
        "audit": requests_ctx.audit,
        "commands_audit": commands_ctx.audit,
        "notifier": commands_ctx.notifier,
    }
    if point == "transition":
        real = requests_ctx.requests
        requests_ctx.requests = lambda uow: Wrapped(real(uow), "decide")
    elif point == "grant":
        real_commands = commands_ctx.commands
        commands_ctx.commands = lambda uow: Wrapped(real_commands(uow), "add")
    elif point in ("grant_record", "decision_record"):
        action = "COMMAND_ISSUED" if point == "grant_record" else "CHILD_REQUEST_APPROVED"
        recorder = commands_ctx.audit if point == "grant_record" else requests_ctx.audit
        double = type("FailingRecorder", (), {})()
        double.record_household_change = fail_on(
            recorder, "record_household_change", lambda *a, **k: k.get("action") == action
        )
        if point == "grant_record":
            commands_ctx.audit = double
        else:
            requests_ctx.audit = double
    else:  # the notifier runs after the commit: the approval stands, delivery is best effort
        commands_ctx.notifier = type("FailingNotifier", (), {})()
        commands_ctx.notifier.deliver = fail_on(saved["notifier"], "deliver")
        commands_ctx.notifier.cancelled = saved["notifier"].cancelled
    try:
        quiet = TestClient(
            business_app, base_url="https://testserver", raise_server_exceptions=False
        )
        failed = decide(quiet, home, request["id"], "approve")
    finally:
        requests_ctx.requests, commands_ctx.commands = saved["requests"], saved["commands"]
        requests_ctx.audit, commands_ctx.audit = saved["audit"], saved["commands_audit"]
        commands_ctx.notifier = saved["notifier"]
    status, grants, records = state(migrated_db, request["id"])
    assert (status == "APPROVED") == (grants == 1) == (records == 1)
    if point == "notifier":  # a post-commit failure never affects the committed answer
        assert (failed.status_code, status, grants) == (200, "APPROVED", 1)
    else:
        assert failed.status_code == 500
        assert (status, grants, records) == ("PENDING", 0, 0)
        assert decide(bclient, home, request["id"], "approve").status_code == 200
        assert state(migrated_db, request["id"]) == ("APPROVED", 1, 1)
