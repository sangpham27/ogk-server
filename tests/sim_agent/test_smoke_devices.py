"""The VPS smokes' device cleanup (scripts/smoke_devices.py; vps.md "Running the smokes").

The 2026-12-18 US10 deployment left two synthetic devices ACTIVE: a US6 smoke stopped at its
third enrolment (429) and never revoked the two it had. Every smoke now tracks the devices it
enrols and, even when a step fails or raises, revokes and removes what is left with the synthetic
parent's session. What cannot be cleaned is reported as a count only, and the run fails.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from scripts.vps_smoke_us2 import Abort, Report

from ogk.platform.clock import FakeClock
from tests._support.accounts import bootstrap_admin
from tests.sim_agent.test_vps_smoke_us10 import run_smoke

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-021")]

A, B = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


def devices_module() -> Any:
    from scripts import smoke_devices  # noqa: PLC0415 - absent until the helper exists

    return smoke_devices


class FakeParent:
    """Answers device calls from a table of (method, path) → status; records every call."""

    def __init__(self, answers: dict[tuple[str, str], int] | None = None) -> None:
        self.answers = answers or {}
        self.calls: list[tuple[str, str]] = []

    def call(self, method: str, path: str, *, json: dict[str, Any] | None = None) -> Any:
        del json
        self.calls.append((method, path))
        status = self.answers.get((method, path))
        if status is None:
            status = 200 if method == "POST" else 204
        if status < 0:
            raise httpx.ConnectError("down")
        return httpx.Response(status)


def report() -> Report:
    return Report(None)


def test_a_device_cleaned_by_the_scenario_needs_nothing_more() -> None:
    fleet, parent, out = devices_module().SmokeDevices(), FakeParent(), report()
    fleet.parent = parent
    fleet.track(A)
    assert fleet.revoke(A).status_code == 200
    assert fleet.remove(A).status_code == 204
    calls = len(parent.calls)
    fleet.release(out)
    assert len(parent.calls) == calls  # no request on a passing run
    assert (out.lines, out.failures) == ([], 0)


def test_after_a_failure_the_rest_is_revoked_and_removed() -> None:
    fleet, parent, out = devices_module().SmokeDevices(), FakeParent(), report()
    fleet.parent = parent
    fleet.track(A)
    fleet.track(B)
    fleet.revoke(B)  # the scenario got as far as revoking one
    fleet.release(out)
    assert parent.calls == [
        ("POST", f"/devices/{B}/revoke"),
        ("POST", f"/devices/{A}/revoke"),
        ("DELETE", f"/devices/{A}"),
        ("DELETE", f"/devices/{B}"),
    ]
    assert out.lines == ["  cleanup after the failure: 2 device(s) revoked and removed"]
    assert out.failures == 0


def test_an_already_revoked_or_removed_device_counts_as_cleaned() -> None:
    answers = {("POST", f"/devices/{A}/revoke"): 409, ("DELETE", f"/devices/{B}"): 404}
    fleet, out = devices_module().SmokeDevices(), report()
    fleet.parent = FakeParent(answers)
    fleet.track(A)
    fleet.track(B)
    fleet.release(out)
    assert out.lines == ["  cleanup after the failure: 2 device(s) revoked and removed"]
    assert out.failures == 0


@pytest.mark.parametrize("status", [401, 409, -1])  # session gone, still deletion-pending, network
def test_a_device_that_cannot_be_cleaned_is_counted_and_fails_the_run(status: int) -> None:
    fleet, out = devices_module().SmokeDevices(), report()
    fleet.parent = FakeParent({("DELETE", f"/devices/{A}"): status})
    fleet.track(A)
    fleet.track(B)
    fleet.release(out)
    assert out.lines == [
        "  cleanup after the failure: 1 device(s) revoked and removed",
        "  orphaned devices: 1",
    ]
    assert out.failures == 1
    assert A not in "".join(out.lines)  # counts only, never an id


def test_without_a_parent_session_every_tracked_device_is_orphaned() -> None:
    fleet, out = devices_module().SmokeDevices(), report()
    fleet.track(A)
    fleet.release(out)
    assert (out.lines, out.failures) == (["  orphaned devices: 1"], 1)


def test_a_device_the_server_ends_itself_is_forgotten() -> None:
    fleet, parent, out = devices_module().SmokeDevices(), FakeParent(), report()
    fleet.parent = parent
    fleet.track(A)
    fleet.forget(A)  # the US8 smoke's deleted child: the server revokes its device
    fleet.release(out)
    assert (parent.calls, out.lines, out.failures) == ([], [], 0)


def test_the_decorator_releases_when_the_scenario_raises() -> None:
    module, parent, out = devices_module(), FakeParent(), report()

    @module.cleans_up
    def scenario(client: Any, report: Report, *, fleet: Any) -> None:
        del client, report
        fleet.parent = parent
        fleet.track(A)
        raise Abort("a step failed")

    with pytest.raises(Abort):
        scenario(object(), out)
    assert ("DELETE", f"/devices/{A}") in parent.calls
    assert out.lines == ["  cleanup after the failure: 1 device(s) revoked and removed"]


def test_a_failed_smoke_leaves_no_active_device(  # noqa: PLR0917 - fixtures
    business_app: Any,
    bclient: TestClient,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The 2026-12-18 case, in-process: the US10 smoke raises after both agents enrolled."""
    from scripts import vps_smoke_us10  # noqa: PLC0415

    def broken(parent: Any, request_id: str) -> dict[str, Any]:
        raise RuntimeError("a step raised")

    monkeypatch.setattr(vps_smoke_us10, "read_request", broken)
    admin = bootstrap_admin(business_app)
    with pytest.raises(RuntimeError):
        run_smoke(business_app, bclient, fake_clock, tmp_path, admin)
    statuses = [row[0] for row in db.execute("SELECT status FROM devices")]
    assert statuses == ["REMOVED", "REMOVED"]
