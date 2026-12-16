"""The VPS smoke test for User Story 8 (scripts/vps_smoke_us8.py; vps.md "Updating to a new
release"; tasks T422, T423).

The script's flow runs in-process against the test app at migration head, through one
TestClient and its WebSockets, so a broken smoke test is found here and not during a deployment.
The server's deletion job is run by the ``settle`` hook here (on the VPS the request starts it).
The report never contains e-mail addresses or ids, shows the host only as ``<host>`` and prints
counts only.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import bootstrap_admin
from tests.agent_sim.client import WsTransport

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-079", "FR-079a", "FR-080", "SC-034")]

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def smoke() -> Any:
    from scripts import vps_smoke_us8  # noqa: PLC0415

    return vps_smoke_us8


def run_smoke(app: Any, client: TestClient, clock: FakeClock, tmp: Path) -> Any:
    module = smoke()
    admin = bootstrap_admin(app)
    report = module.Report8(None)
    module.run(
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
    business_app: Any, bclient: TestClient, fake_clock: FakeClock, tmp_path: Path
) -> None:
    report = run_smoke(business_app, bclient, fake_clock, tmp_path)
    assert report.failures == 0, report.lines
    text = "\n".join(report.lines)
    for label in (
        "three agents enroll: two for child A, one for child B",
        "agent 1 opens the WebSocket (hello)",
        "both agents of child A upload their events (all ACCEPTED)",
        "the parent requests the activity deletion (202)",
        "the same Idempotency-Key returns the same request (200)",
        "agent 1 confirms over the WebSocket",
        "agent 2 confirms in its next REST heartbeat",
        "the request is COMPLETED and both instructions CONFIRMED",
        "the old events sent again are DUPLICATE",
        "a new event in the deleted range is DISCARDED DELETED_RANGE",
        "the parent deletes child B (202)",
        "child B is 404",
        "agent 3's policy fetch is 403 DEVICE_DELETION_PENDING",
        "agent 3 confirms the CHILD instruction",
        "agent 3 is then refused DEVICE_REVOKED and wipes its state",
        "the parent revokes and removes child A's devices",
    ):
        assert f"[PASS] {label}" in text, label
    assert "@" not in text
    assert "<host>" in text
    assert not UUID.search(text)
    for reminder in ("deletions.jsonl", "systemctl restart ogk", "end_day_cleared_at"):
        assert reminder in text, reminder
    assert "MemoryCurrent" in text


def test_a_wrong_outcome_is_a_fail(
    business_app: Any,
    bclient: TestClient,
    fake_clock: FakeClock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The outcome checks are real: a server that took a replayed event back fails them."""
    module = smoke()

    def accepted(*args: Any, **kwargs: Any) -> list[tuple[str, str | None]]:
        del args, kwargs
        return [("ACCEPTED", None)]

    monkeypatch.setattr(module, "replay", accepted)
    report = run_smoke(business_app, bclient, fake_clock, tmp_path)
    assert report.failures == 2, report.lines  # the two replay checks
    text = "\n".join(report.lines)
    assert "[FAIL] the old events sent again are DUPLICATE" in text
    assert "[FAIL] a new event in the deleted range is DISCARDED DELETED_RANGE" in text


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
