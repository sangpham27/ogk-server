"""WebSocket memory: 300 open sockets with heartbeats (task T324, lock-in; R-43; plan risk
"WebSocket memory on the 1 GiB VPS").

300 devices are enrolled first (the enrollment rate limit is raised for this test only), one
socket is opened and closed to warm the code paths, then the resident set size is read. 300
sockets are opened (``hello`` each) and each sends one heartbeat and reads its ack. The RSS
growth must be at most 64 MiB and every outgoing queue stays bounded (at most 8). The process
holds both the server and the 300 test clients, so the number is an upper bound for the server.
The value goes to the ``ws_memory_300`` report; group (k) re-measures on the VPS.
"""

from __future__ import annotations

import contextlib
import gc
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from tests.api.devices.conftest import Household
from tests.perf.harness import Measurement, rss_bytes
from tests.ws.conftest import WS, beat_payload, device, frame, on_loop, registry

pytestmark = [pytest.mark.perf, pytest.mark.req("NFR-011")]

SOCKETS = 300
LIMIT_MIB = 64.0
MIB = 1024 * 1024


@pytest.fixture
def business_app(
    settings: Settings,
    migrated_db: Any,
    fake_clock: FakeClock,
    fast_hasher: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    """The business application with room for 300 enrollments in one window."""
    import ogk.modules.devices.application.services as device_services  # noqa: PLC0415
    from ogk.bootstrap import build_container  # noqa: PLC0415
    from ogk.main import create_app  # noqa: PLC0415

    monkeypatch.setattr(device_services, "ENROLLMENT_LIMIT", SOCKETS + 10)
    return create_app(
        settings,
        build_container(settings, clock=fake_clock, hasher=fast_hasher),
        start_jobs=False,
    )


def test_300_sockets_add_at_most_64_mib(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    devices = [device(bclient, home) for _ in range(SOCKETS)]
    gateway = registry(business_app)
    with bclient.websocket_connect(WS, headers=devices[0].headers()) as warm:
        assert warm.receive_json()["type"] == "hello"
    gc.collect()
    before = rss_bytes()

    with contextlib.ExitStack() as stack:
        sockets = []
        for agent in devices:
            ws = stack.enter_context(bclient.websocket_connect(WS, headers=agent.headers()))
            assert ws.receive_json()["type"] == "hello"
            sockets.append(ws)
        for ws in sockets:
            ws.send_json(frame("heartbeat", beat_payload(fake_clock)))
            assert ws.receive_json()["type"] == "heartbeat.ack"
        assert on_loop(bclient, gateway.connection_count) == SOCKETS
        assert on_loop(bclient, gateway.largest_queue) <= 8
        gc.collect()
        grown = (rss_bytes() - before) / MIB

    measurement = Measurement(
        "ws_memory_300",
        unit="MiB",
        clock="wall",
        limit=LIMIT_MIB,
        description="RSS growth: 300 open device sockets, one heartbeat each (dev machine)",
    )
    measurement.record(round(grown, 2), sockets=SOCKETS, rss_before_mib=round(before / MIB, 1))
    measurement.write()
    assert grown <= LIMIT_MIB, f"{grown:.1f} MiB"
