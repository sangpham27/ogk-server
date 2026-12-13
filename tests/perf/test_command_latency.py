"""SC-004: issue to EXECUTED with the connected simulated agent (task T170, lock-in; research
R-79; SC-004 simulated only, the real-agent validation is T255).

One simulated agent on the WebSocket. For each type, 20 trials: the parent issues, a reader
thread handles the pushed ``command.deliver`` (``command.ack``, the instant simulated execution,
``command.result``) and sets an event; the main thread waits on it (bounded at 5 s, no sleeps),
then reads ``GET /commands/{id}``, which must show ``EXECUTED``. Each trial's wall time, from the
issue request to that read, goes to ``command_latency.json``; p95 per type must be <= 5 s. The
virtual clock moves 7 s between trials, so the 10-per-minute limit never applies.
"""

from __future__ import annotations

import json
import random
import threading
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent, WsTransport
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, new_code
from tests.perf.harness import Measurement, report_dir, stopwatch

pytestmark = [pytest.mark.perf, pytest.mark.req("SC-004")]

TRIALS = 20
KINDS = ("LOCK", "UNLOCK", "GRANT_EXTRA_TIME")
PUSH_WAIT_SEC = 5.0
LIMIT_SEC = 5.0  # SC-004: p95 per type
TZ = ZoneInfo("Europe/Berlin")


def test_each_command_type_is_executed_within_5_seconds_at_p95(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = SimulatedAgent(
        HttpTransport(bclient),
        StateStore(tmp_path / "agent.json"),
        Computer("fp-perf-commands-0001"),
        ws=WsTransport.over(bclient),
        rng=random.Random(7),  # noqa: S311 - jitter only
        today=lambda: fake_clock.now().astimezone(TZ).date(),
        clock=fake_clock.now,
    )
    agent.enroll(new_code(bclient, home))
    measurements = {
        kind: Measurement(
            f"command_latency_{kind.lower()}",
            unit="s",
            clock="wall",
            limit=LIMIT_SEC,
            description=f"{kind}: issue request start -> the parent reads EXECUTED (WebSocket)",
        )
        for kind in KINDS
    }
    with agent.socket() as sock:
        for trial in range(TRIALS):
            for kind in KINDS:
                fake_clock.advance(seconds=7)
                done = threading.Event()
                issued: list[str] = []
                failure: list[BaseException] = []

                def handle(
                    sock: Any = sock,
                    done: threading.Event = done,
                    issued: list[str] = issued,
                    failure: list[BaseException] = failure,
                ) -> None:
                    try:
                        while not issued or issued[0] not in agent.state.command_results:
                            sock.pump()
                    except BaseException as exc:  # noqa: BLE001 - reported by the main thread
                        failure.append(exc)
                    done.set()

                with stopwatch() as elapsed:
                    reader = threading.Thread(target=handle, daemon=True)
                    reader.start()
                    response = bclient.post(
                        f"{API}/devices/{agent.state.device_id}/commands",
                        json={"type": kind},
                        headers=home.session.headers(),
                    )
                    assert response.status_code == 201, response.text
                    issued.append(response.json()["id"])
                    assert done.wait(PUSH_WAIT_SEC), f"{kind} trial {trial + 1}: no result in 5 s"
                    assert not failure, failure
                    read = bclient.get(
                        f"{API}/commands/{issued[0]}", headers=home.session.headers()
                    )
                    seconds = elapsed()
                assert read.json()["status"] == "EXECUTED", read.text
                measurements[kind].record(seconds, seq=response.json()["seq"])
    report: dict[str, Any] = {"name": "command_latency", "types": {}}
    for kind, measurement in measurements.items():
        summary = measurement.summary()
        assert summary["n"] == TRIALS
        assert summary["p95"] <= LIMIT_SEC, (kind, summary)
        report["types"][kind] = measurement.report()
    target = report_dir()
    target.mkdir(parents=True, exist_ok=True)
    (target / "command_latency.json").write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
