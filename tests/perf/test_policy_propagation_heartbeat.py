"""SC-015, heartbeat-only path on the virtual clock (task T321, lock-in; US3.14; FR-098, SC-015;
R-44).

One injectable clock drives both the server ``Clock`` and the simulated agent's heartbeat
schedule (every 60 s, REST only, no socket). 20 trials, each with the publish at a different
offset inside the 60 s interval (1 s - 59 s after a heartbeat that was in sync). The **first**
heartbeat after the publication must answer ``sync_required`` and the agent must hold the new
version after that fetch, never on a later heartbeat. The virtual latency (next heartbeat minus
publish time; the fetch takes no virtual time) is <= 60 s and goes to the
``policy_propagation_heartbeat`` report.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, new_code
from tests.api.policies.conftest import content, publish
from tests.perf.harness import Measurement

pytestmark = [pytest.mark.perf, pytest.mark.req("SC-015", "FR-098")]

TRIALS = 20
INTERVAL_SEC = 60


def offsets() -> list[int]:
    """1 .. 59 s, spread over the trials."""
    return [1 + round(i * 58 / (TRIALS - 1)) for i in range(TRIALS)]


def test_the_first_heartbeat_after_a_publish_delivers_it(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = SimulatedAgent(
        HttpTransport(bclient),
        StateStore(tmp_path / "agent.json"),
        Computer("fp-perf-heartbeat-0001"),
        today=lambda: fake_clock.now().date(),
    )
    agent.enroll(new_code(bclient, home))
    assert agent.heartbeat() == "applied"
    measurement = Measurement(
        "policy_propagation_heartbeat",
        unit="s",
        clock="virtual",
        limit=float(INTERVAL_SEC),
        description="publish -> the first heartbeat after it delivers the new version (no socket)",
    )
    for trial, offset in enumerate(offsets()):
        fake_clock.advance(seconds=INTERVAL_SEC)
        assert agent.heartbeat() == "in-sync"  # the heartbeat before the publication
        before = agent.state.applied_revision
        fake_clock.advance(seconds=offset)
        published_at = fake_clock.now()
        response = publish(bclient, home, trial + 1, content(weekday_quota_min=30 + trial))
        assert response.status_code == 201, response.text
        fake_clock.advance(seconds=INTERVAL_SEC - offset)
        assert agent.heartbeat() == "applied"  # the first heartbeat after it
        assert agent.state.applied_revision == before + 1
        latency = (fake_clock.now() - published_at).total_seconds()
        assert 0 < latency <= INTERVAL_SEC
        measurement.record(latency, offset_sec=offset, revision=agent.state.applied_revision)
    assert sorted({t["offset_sec"] for t in measurement.trials}) == offsets()
    measurement.write()
