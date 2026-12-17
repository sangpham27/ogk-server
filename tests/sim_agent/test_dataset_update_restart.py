"""Delivery of a dataset release after the restart (task T343; FR-107, SC-022; research R-51;
Contract Pack v1.4.0, agent-sync-protocol §9, websocket-protocol §6.1 and §8).

A WebSocket agent and a heartbeat-only agent hold a document on one virtual clock. The service
stops; while it is down both keep failing until their backoff is at its **maximum** (REST
``min(10 min, 5 s x 2^n)``, WebSocket ``min(60 s, 1 s x 2^n)``), each having sent a heartbeat
just before the stop. The database is upgraded through migration 0006 and the service starts
again. Measured from each agent's **first successful contact** (the WebSocket ``hello``, or the
first REST heartbeat that gets a response):

- the agent resets its backoff and sends a heartbeat at once, gets ``sync_required`` and
  fetches, and holds the new revision within one heartbeat interval (60 s + 5 s) plus the fetch;
- ``hello.latest_effective_revision`` is already one higher, and no ``policy.updated`` is
  needed (none can be sent: the release ran while no socket was open).

Waiting is simulated on the virtual clock (no sleeps).
"""

from __future__ import annotations

import contextlib
import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ogk.modules.devices.application.ports import NoUsageTombstones
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from tests._support.db import migrate
from tests.agent_sim.client import (
    Computer,
    HttpTransport,
    SimulatedAgent,
    WsSession,
    WsTransport,
)
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, admin, new_code, new_household

__all__ = ["admin"]

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-107", "SC-022")]

HEARTBEAT_SEC, JITTER_SEC = 60.0, 5.0
BOUND_SEC = HEARTBEAT_SEC + JITTER_SEC  # plus the fetch, which takes no virtual time here
REST_CAP_SEC, WS_CAP_SEC = 600.0, 60.0
FAILURES = 8  # enough for both backoffs to reach their caps (5 s x 2^7 > 600 s, 2^6 > 60 s)


@dataclass
class Service:
    """The server as the agents see it: a running app's client, or nothing while stopped."""

    client: TestClient | None = None
    requests: list[str] = field(default_factory=list)

    def running(self) -> TestClient:
        if self.client is None:
            raise httpx.ConnectError("the service is stopped")
        return self.client


class ServiceHttp(HttpTransport):
    def __init__(self, service: Service) -> None:
        self.service = service

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        self._client = self.service.running()
        self.service.requests.append(f"{method} {path}")
        return super().request(method, path, **kwargs)


def service_ws(service: Service) -> WsTransport:
    @contextlib.contextmanager
    def connect(url: str, headers: dict[str, str]) -> Iterator[WsSession]:
        with service.running().websocket_connect(url, headers=headers) as session:
            yield session

    return WsTransport(connect)


@pytest.fixture
def migrated_db(settings: Settings) -> Path:
    """The release before the dataset: a database at 0005."""
    target = settings.database_file
    target.parent.mkdir(parents=True, exist_ok=True)
    migrate(target, "0005")
    return target


@pytest.fixture
def restart(settings: Settings, fake_clock: FakeClock, fast_hasher: Any) -> Callable[[], Any]:
    def start() -> Any:
        from ogk.bootstrap import build_container  # noqa: PLC0415
        from ogk.main import create_app  # noqa: PLC0415

        return create_app(settings, build_container(settings, clock=fake_clock, hasher=fast_hasher))

    return start


class NoCommandsYet:
    """The release before US6 had no commands table: its heartbeats and sockets list none
    (US6 group (f), approved 2026-12-13; the app after the upgrade uses the real queue)."""

    def unacknowledged(self, uow: Any, device_id: Any, limit: int = 50) -> list[Any]:
        return []

    def deliver_in(self, uow: Any, device_id: Any, limit: int = 50) -> list[Any]:
        return []


class NoInstructionsYet:
    """The release before US8 had no deletion instructions: its heartbeats and sockets list none
    (US8 group (h), pre-update stub; the app after the upgrade uses privacy's instructions)."""

    def open(self, device_id: Any) -> list[Any]:
        return []

    def deliver_in(self, uow: Any, device_id: Any) -> list[Any]:
        return []

    def mark_delivered(self, device_id: Any, instruction_id: Any) -> None:
        return None


def new_agent(
    service: Service, path: Path, clock: FakeClock, seed: int, *, websocket: bool
) -> SimulatedAgent:
    return SimulatedAgent(
        ServiceHttp(service),
        StateStore(path),
        Computer(f"fp-restart-agent-{seed:04d}"),
        ws=service_ws(service) if websocket else None,
        rng=random.Random(seed),  # noqa: S311 - jitter only
        today=lambda: clock.now().date(),
    )


def test_a_dataset_release_reaches_both_agents_from_the_worst_case_backoff(
    business_app: Any,
    admin: Any,
    *,
    settings: Settings,
    restart: Callable[[], Any],
    fake_clock: FakeClock,
    tmp_path: Path,
) -> None:
    service = Service()
    rest = new_agent(service, tmp_path / "rest.json", fake_clock, 11, websocket=False)
    socket = new_agent(service, tmp_path / "ws.json", fake_clock, 12, websocket=True)

    # The release before the dataset: both agents hold a document and just sent a heartbeat.
    gateway = business_app.state.container.business.gateway
    object.__setattr__(gateway.ctx, "commands", NoCommandsYet())  # the database is at 0005
    # The release before US8 had no deletion tombstones: its heartbeats discard no date (US8
    # group (g), pre-update stub approved 2026-12-15; the app after the upgrade reads them).
    devices = business_app.state.container.business.devices
    object.__setattr__(devices.ctx, "usage_tombstones", NoUsageTombstones())
    object.__setattr__(gateway.ctx, "instructions", NoInstructionsYet())  # US8 group (h), too
    with TestClient(business_app, base_url="https://testserver") as old:
        service.client = old
        home: Household = new_household(business_app, old, admin, "restart@example.test")
        for agent in (rest, socket):
            agent.enroll(new_code(old, home))
            assert agent.sync_policy() == "applied"
            assert agent.heartbeat() == "in-sync"
        held = {id(a): a.state.applied_revision for a in (rest, socket)}
    service.client = None  # the service stops for the update

    # Worst case: every attempt fails until both backoffs are at their maximum.
    for _ in range(FAILURES):
        assert rest.heartbeat() == "offline"
        fake_clock.advance(seconds=rest.next_heartbeat_delay())
        with pytest.raises(httpx.TransportError), socket.socket():
            pass
        fake_clock.advance(seconds=socket.backoff.next())
    assert rest.next_heartbeat_delay() >= REST_CAP_SEC * 0.8
    assert socket.backoff.next() >= WS_CAP_SEC * 0.8

    migrate(settings.database_file)  # 0006 raises both devices' revisions by one
    with TestClient(restart(), base_url="https://testserver") as client:
        service.client = client
        service.requests.clear()

        # Heartbeat-only agent: its next retry is its first successful contact.
        fake_clock.advance(seconds=rest.next_heartbeat_delay())
        contact = fake_clock.now()
        assert rest.heartbeat() == "applied"  # sync_required, then the fetch
        assert rest.state.applied_revision == held[id(rest)] + 1
        assert (fake_clock.now() - contact).total_seconds() <= BOUND_SEC
        delay = rest.next_heartbeat_delay()  # the backoff was reset: the normal interval
        assert HEARTBEAT_SEC - JITTER_SEC <= delay <= HEARTBEAT_SEC + JITTER_SEC

        # WebSocket agent: refresh if needed, connect; hello is its first successful contact.
        socket.refresh()
        contact = fake_clock.now()
        with socket.socket() as opened:
            assert opened.hello["latest_effective_revision"] == held[id(socket)] + 1
            # On connecting, the agent reset its backoff, sent a heartbeat at once and fetched;
            # no server push was read.
            assert socket.state.applied_revision == held[id(socket)] + 1
            assert opened.connected_heartbeat == "applied"
        assert (fake_clock.now() - contact).total_seconds() <= BOUND_SEC
        assert 0.8 <= socket.backoff.next() <= 1.2  # reset: the first step again
        assert HEARTBEAT_SEC - JITTER_SEC <= socket.next_heartbeat_delay() <= BOUND_SEC
        assert service.requests.count("GET /device/policy") == 2  # one fetch per agent
