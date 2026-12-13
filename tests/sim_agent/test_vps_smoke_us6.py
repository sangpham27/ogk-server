"""The VPS smoke test for User Story 6 (scripts/vps_smoke_us6.py; vps.md step 11; tasks T386,
T387).

The script's flow runs in-process against the test app at migration head, through one
TestClient and its WebSockets, on the virtual clock (its waits move the clock, no sleeps), so a
broken smoke test is found here and not during a deployment. Its report never contains e-mail
addresses or ids, shows the host only as ``<host>`` and prints the p95 per command type.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from scripts import vps_smoke_us6 as smoke

from ogk.platform.clock import FakeClock
from tests._support.accounts import bootstrap_admin
from tests.agent_sim.client import WsTransport

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("SC-004", "FR-115", "FR-118", "FR-119")]

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def run_smoke(
    app: Any,
    client: TestClient,
    clock: FakeClock,
    tmp: Path,
    connections: Callable[[], int | None] = lambda: None,
) -> Any:
    admin = bootstrap_admin(app)
    report = smoke.Report6(None)
    smoke.run(
        client,
        WsTransport.over(client),
        admin.email,
        admin.password,
        report,
        state_dir=tmp,
        clock=clock.now,
        wait=lambda seconds: clock.advance(seconds=seconds),
        connections=connections,
    )
    return report


def test_the_smoke_flow_passes_against_the_app(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock, tmp_path: Path
) -> None:
    report = run_smoke(business_app, bclient, fake_clock, tmp_path)
    assert report.failures == 0, report.lines
    text = "\n".join(report.lines)
    for label in (
        "three agents enroll, one per command type",
        "the three WebSockets open (hello)",
        "all 60 commands are EXECUTED, each executed once by its agent",
        "a repeated Idempotency-Key returns the same command (200)",
        "a LOCK issued while offline is SUPERSEDED by the later UNLOCK",
        "the next heartbeat executes the UNLOCK, never the superseded LOCK",
        "10 commands in a minute are accepted, the 11th is 429 with Retry-After",
        "revoking the device closes its open commands (EXPIRED)",
        "a new command for the revoked device is 409",
        "a result after the expiry is answered EXPIRED, unchanged",
        "the parent revokes and removes every smoke device",
    ):
        assert f"[PASS] {label}" in text, label
    for kind in ("LOCK", "UNLOCK", "GRANT_EXTRA_TIME"):
        assert re.search(rf"\[PASS\] {kind}: p95 \d+\.\d{{3}} s over 20 trials \(limit 5 s\)", text)
    assert "@" not in text
    assert "<host>" in text
    assert not UUID.search(text)
    assert "MemoryCurrent" in text  # the closing reminder


def test_a_wrong_outcome_is_a_fail(
    business_app: Any,
    bclient: TestClient,
    fake_clock: FakeClock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The supersession check is real: a server that kept the LOCK open fails it."""
    original = smoke.command_status

    def kept_open(parent: Any, command_id: str) -> str:
        status = original(parent, command_id)
        return "PENDING" if status == "SUPERSEDED" else status

    monkeypatch.setattr(smoke, "command_status", kept_open)
    report = run_smoke(business_app, bclient, fake_clock, tmp_path)
    assert report.failures == 1, report.lines
    text = "\n".join(report.lines)
    assert "[FAIL] a LOCK issued while offline is SUPERSEDED by the later UNLOCK" in text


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
        smoke.main(argv)
    assert exc.value.code != 0


# A reconnect is expected after an idle wait: the VPS run on 2026-12-13 (release bbf3f375081e)
# counted 21 connections because httpx closed the idle connection after its default 5 s, shorter
# than the 6.5 s between rounds (docs/evidence/vps-us6.txt).

LABEL = "every HTTP request went over one connection between idle waits"


def test_reconnects_after_the_two_idle_waits_are_expected(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock, tmp_path: Path
) -> None:
    report = run_smoke(business_app, bclient, fake_clock, tmp_path, connections=lambda: 3)
    assert report.failures == 0, report.lines
    assert f"  [PASS] {LABEL}  (3 connection(s), 2 idle wait(s) of 30 s or more)" in report.lines


def test_a_reconnect_without_an_idle_wait_is_a_fail(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock, tmp_path: Path
) -> None:
    report = run_smoke(business_app, bclient, fake_clock, tmp_path, connections=lambda: 4)
    assert report.failures == 1, report.lines
    assert f"  [FAIL] {LABEL}  (4 connection(s), 2 idle wait(s) of 30 s or more)" in report.lines


def test_the_client_keeps_its_connection_between_rounds() -> None:
    limits = smoke.client_limits()
    assert limits.max_connections == limits.max_keepalive_connections == 1
    assert limits.keepalive_expiry == smoke.KEEPALIVE_SEC > smoke.ROUND_SEC


def test_connections_are_counted_by_stream_not_by_a_reused_id() -> None:
    """Each stream is kept, so a closed stream's id can't be reused by the next one."""
    counter = smoke.ConnectionCounter()
    for _ in range(3):
        counter.track(_Response(object()))
    first = _Response(object())
    counter.track(first)
    counter.track(first)
    assert counter.count() == 4


class _Response:
    def __init__(self, stream: object) -> None:
        self.extensions = {"network_stream": stream}
