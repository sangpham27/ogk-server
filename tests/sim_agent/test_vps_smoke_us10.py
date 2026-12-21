"""The VPS smoke test for User Story 10 (scripts/vps_smoke_us10.py; vps.md "Updating to a new
release"; tasks T448, T449; research R-104; analysis M4).

The script's flow runs in-process against the test app at migration head, through one
TestClient and its WebSocket, so a broken smoke test is found here and not during a deployment.
The report never contains e-mail addresses or ids, shows the host only as ``<host>``, prints
counts only, and reports the p95 of the list, submit and approve routes. It creates only its own
synthetic household: the US8 smoke passes before and after it in the same application.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import bootstrap_admin
from tests.agent_sim.client import WsTransport

pytestmark = [
    pytest.mark.sim_agent,
    pytest.mark.req("FR-063", "FR-065", "FR-066", "FR-067", "SC-011", "SC-038"),
]

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def smoke() -> Any:
    from scripts import vps_smoke_us10  # noqa: PLC0415 - absent until T449

    return vps_smoke_us10


def household_details(db: sqlite3.Connection) -> Any:
    query = (
        "SELECT new_value FROM household_audit_records WHERE new_value IS NOT NULL"
        " ORDER BY occurred_at, seq"
    )
    return lambda: [row[0] for row in db.execute(query)]


def run_smoke(
    app: Any, client: TestClient, clock: FakeClock, tmp: Path, admin: Any, *,
    db: sqlite3.Connection | None = None,
) -> Any:  # fmt: skip
    module = smoke()
    report = module.Report10(None)
    module.run(
        client,
        WsTransport.over(client),
        admin.email,
        admin.password,
        report,
        state_dir=tmp,
        clock=clock.now,
        settle=lambda: None,
        audit_details=None if db is None else household_details(db),
    )
    return report


def run_us8(app: Any, client: TestClient, clock: FakeClock, tmp: Path, admin: Any) -> Any:
    from scripts import vps_smoke_us8  # noqa: PLC0415

    report = vps_smoke_us8.Report8(None)
    vps_smoke_us8.run(
        client,
        WsTransport.over(client),
        admin.email,
        admin.password,
        report,
        state_dir=tmp,
        clock=clock.now,
        settle=lambda: app.state.container.jobs.run_once("privacy_deletions"),
    )
    return report


def test_the_smoke_flow_passes_against_the_app(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock, tmp_path: Path,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    report = run_smoke(
        business_app, bclient, fake_clock, tmp_path, bootstrap_admin(business_app), db=db
    )
    assert report.failures == 0, report.lines
    text = "\n".join(report.lines)
    for label in (
        "two agents enroll for one child",
        "agent 1 opens the WebSocket (hello)",
        "agent 1 asks for more time (201 PENDING)",
        "the same Idempotency-Key returns the same request (200)",
        "the parent approves it (200 APPROVED with a grant)",
        "the grant is delivered over the WebSocket and executed",
        "the request shows APPROVED with the grant EXECUTED",
        "a website report from an m. host is stored as its registrable domain",
        "the parent rejects it with a note the child view shows",
        "a second approval is 409 REQUEST_ALREADY_RESOLVED",
        "a child reports a blocked application (201)",
        "the parent rejects the application report and no command is created",
        "the household audit detail of the decision carries no executable",
        "agent 2 asks for more time (201)",
        "approval for the revoked agent 2 is 409 TARGET_DEVICE_INACTIVE",
        "the request is still PENDING and can be rejected",
        "the fourth pending request of a type is 409 TOO_MANY_PENDING_REQUESTS",
        "the parent revokes and removes every smoke device",
    ):
        assert f"[PASS] {label}" in text, label
    for route in ("list", "submit", "approve"):
        assert re.search(rf"{route}: p95 \d+\.\d{{3}} s over 10 calls", text), route
    assert "@" not in text
    assert "<host>" in text
    assert not UUID.search(text)
    for reminder in ("MemoryCurrent", "MemoryPeak", "database size", "expire_child_requests"):
        assert reminder in text, reminder


def test_a_wrong_outcome_is_a_fail(
    business_app: Any,
    bclient: TestClient,
    fake_clock: FakeClock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The checks are real: a server that approved the inactive device's request fails one."""
    module = smoke()
    original = module.read_request

    def approved_anyway(parent: Any, request_id: str) -> dict[str, Any]:
        body: dict[str, Any] = original(parent, request_id)
        return {**body, "status": "APPROVED"} if body.get("status") == "PENDING" else body

    monkeypatch.setattr(module, "read_request", approved_anyway)
    report = run_smoke(business_app, bclient, fake_clock, tmp_path, bootstrap_admin(business_app))
    assert report.failures == 1, report.lines
    assert "[FAIL] the request is still PENDING and can be rejected" in "\n".join(report.lines)


def test_the_earlier_smokes_pass_before_and_after_it(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock, tmp_path: Path
) -> None:
    admin = bootstrap_admin(business_app)
    reports = [
        run_us8(business_app, bclient, fake_clock, tmp_path / "us8-before", admin),
        run_smoke(business_app, bclient, fake_clock, tmp_path / "us10", admin),
        run_us8(business_app, bclient, fake_clock, tmp_path / "us8-after", admin),
    ]
    assert [r.failures for r in reports] == [0, 0, 0], [r.lines for r in reports]


@pytest.mark.parametrize(
    "argv",
    [
        ["--admin-email", "admin@example.test"],  # no host
        ["--base", "https://ogk.example.test"],  # no e-mail
        ["--base", "http://ogk.example.test", "--admin-email", "admin@example.test"],
    ],
)
def test_host_and_email_are_required_https_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        smoke().main(argv)
    assert exc.value.code != 0
