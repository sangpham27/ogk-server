"""SC-015, WebSocket path: publish to applied on the simulated agent (task T127, lock-in;
US3.13; SC-015; SC-003 and NFR-011 simulated only, the real-agent validation is T255).

20 trials on one open socket: the parent publishes, a reader thread handles the next message
(``policy.updated`` -> fetch, verify, apply) and sets an event; the main thread waits on the
event, bounded at 5 s (no sleeps). Each trial is asserted at <= 60 s wall clock and the values go
to the ``policy_propagation_ws`` report.
"""

from __future__ import annotations

import random
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent, WsTransport
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, new_code
from tests.api.policies.conftest import content, publish
from tests.perf.harness import Measurement, stopwatch

pytestmark = [pytest.mark.perf, pytest.mark.req("SC-015", "SC-003", "NFR-011")]

TRIALS = 20
PUSH_WAIT_SEC = 5.0
LIMIT_SEC = 60.0


def test_a_publish_reaches_the_agent_over_the_websocket(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = SimulatedAgent(
        HttpTransport(bclient),
        StateStore(tmp_path / "agent.json"),
        Computer("fp-perf-websocket-0001"),
        ws=WsTransport.over(bclient),
        rng=random.Random(5),  # noqa: S311 - jitter only
        today=lambda: fake_clock.now().date(),
    )
    agent.enroll(new_code(bclient, home))
    measurement = Measurement(
        "policy_propagation_ws",
        unit="s",
        clock="wall",
        limit=LIMIT_SEC,
        description="publish request start -> simulated agent holds the new version (WebSocket)",
    )
    with agent.socket() as sock:
        assert sock.connected_heartbeat == "applied"  # v1.4.0: a heartbeat at once on connect
        for trial in range(TRIALS):
            outcome: list[str] = []
            done = threading.Event()

            def handle(
                sock: Any = sock, outcome: list[str] = outcome, done: threading.Event = done
            ) -> None:
                outcome.append(sock.pump())
                done.set()

            with stopwatch() as elapsed:
                reader = threading.Thread(target=handle, daemon=True)
                reader.start()
                published = publish(bclient, home, trial + 1, content(weekday_quota_min=30 + trial))
                assert published.status_code == 201, published.text
                assert done.wait(PUSH_WAIT_SEC), f"trial {trial + 1}: no push within 5 s"
                seconds = elapsed()
            assert outcome == ["policy-applied"]
            assert agent.state.applied_revision == trial + 2
            assert seconds <= LIMIT_SEC
            measurement.record(seconds, revision=agent.state.applied_revision)
    measurement.write()
    assert measurement.summary()["n"] == TRIALS
