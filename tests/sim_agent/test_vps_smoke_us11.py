"""The VPS smoke test for User Story 11 (scripts/vps_smoke_us11.py; vps.md "Updating to a new
release"; task T457; research R-104).

The script's flow runs in-process against the test app at migration head through one TestClient,
so a broken smoke test is found here, not during a deployment. The report never contains an
e-mail address, subject, domain or id, shows the host only as ``<host>``, prints counts and p95s
only, and creates only its own synthetic household. Parent and child-view bodies are byte-for-byte
identical (SC-041); reading the reports writes no household audit record (SC-042), checked here
with a database-backed counter the real VPS run does not have.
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

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-068", "FR-072", "SC-041", "SC-042")]

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def smoke() -> Any:
    from scripts import vps_smoke_us11  # noqa: PLC0415 - absent until T458

    return vps_smoke_us11


def audit_counter(db: sqlite3.Connection) -> Any:
    return lambda: db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0]


def run_smoke(
    client: TestClient, clock: FakeClock, tmp: Path, admin: Any, db: sqlite3.Connection
) -> Any:
    module = smoke()
    report = module.Report11(None)
    module.run(
        client,
        admin.email,
        admin.password,
        report,
        state_dir=tmp,
        clock=clock.now,
        audit_rows=audit_counter(db),
    )
    return report


def test_the_smoke_flow_passes_against_the_app(
    business_app: Any,
    bclient: TestClient,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
) -> None:
    report = run_smoke(bclient, fake_clock, tmp_path, bootstrap_admin(business_app), db)
    assert report.failures == 0, report.lines
    text = "\n".join(report.lines)
    for label in (
        "the administrator signs in",
        "parent creates the child (201)",
        "a pairing code (201)",
        "the agent reports a heartbeat (usage)",
        "the Tray UI obtains a child-view token",
        "top applications is non-empty",
        "top domains is non-empty",
        "blocked counts are non-zero",
        "/child-view/screen-time answers 200",
        "reading the reports wrote no household audit record",
        "the parent revokes and removes every smoke device",
    ):
        assert f"[PASS] {label}" in text, label
    for name in ("screen-time", "top-applications", "top-domains", "blocked-counts"):
        assert f"[PASS] report {name}: parent 200 and child-view 200" in text, name
        assert f"[PASS] report {name}: parent and child-view are byte-for-byte identical" in text
        assert re.search(rf"{name}: p95 \d+\.\d{{3}} s over 10 calls", text), name
    # On a passing run the device is released in the normal path, not by the failure cleanup.
    assert "cleanup after the failure" not in text
    assert "orphaned devices" not in text
    assert "@" not in text
    assert "<host>" in text
    assert not UUID.search(text)
    for reminder in ("MemoryCurrent", "MemoryPeak", "database size"):
        assert reminder in text, reminder


def test_at_most_three_sign_ins_and_one_enrolment(
    business_app: Any,
    bclient: TestClient,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
) -> None:
    calls: list[str] = []
    original = bclient.request

    def record(method: str, url: str, **kwargs: Any) -> Any:
        path = str(url)
        if path.endswith("/auth/login"):
            calls.append("sign-in")
        if path.endswith("/device/enrollments"):
            calls.append("enrol")
        return original(method, url, **kwargs)

    bclient.request = record  # type: ignore[method-assign]
    run_smoke(bclient, fake_clock, tmp_path, bootstrap_admin(business_app), db)
    assert calls.count("sign-in") <= 3, calls
    assert calls.count("enrol") <= 1, calls


def test_a_wrong_outcome_is_a_fail(  # noqa: PLR0917 - fixtures
    business_app: Any,
    bclient: TestClient,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The checks are real: a report route that does not answer 200 fails the smoke."""
    module = smoke()
    admin = bootstrap_admin(business_app)
    monkeypatch.setattr(module, "REPORTS", (*module.REPORTS, "made-up"))  # a 404 route
    report = module.Report11(None)
    with pytest.raises(module.Abort):
        module.run(
            bclient,
            admin.email,
            admin.password,
            report,
            state_dir=tmp_path,
            clock=fake_clock.now,
            audit_rows=audit_counter(db),
        )
    assert report.failures > 0  # the parent-200 check for the made-up report failed
