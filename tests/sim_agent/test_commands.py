"""The simulated agent's command handling (tasks T169, T168; websocket-protocol §5.3, §5.4, §6.4,
§6.5; agent-sync-protocol §6, §10; spec US6.12, US6.16 - US6.19).

On ``command.deliver`` (or in a heartbeat's ``commands`` list) the agent:

1. re-sends the stored result of a command it already completed, and does nothing else;
2. fails it ``EXPIRED_ON_DEVICE`` when the server's time (its own clock plus the offset kept from
   ``server_time``) is at or after ``expires_at``;
3. fails a ``LOCK`` / ``UNLOCK`` ``SUPERSEDED_ON_DEVICE`` when its ``seq`` is lower than the
   highest lock-family ``seq`` it executed;
4. otherwise acknowledges, executes and reports. ``LOCK`` keeps exemptions reachable; ``UNLOCK``
   removes only the command lock; an executed grant adds 15 minutes to that local day's quota.

``command.cancelled`` drops a queued command. Results, the lock and the grants are persisted, so
they survive an agent restart and a lost connection. Frames for commands the server does not know
are built here only to reach the local rules the server never triggers itself (the server neither
delivers overdue commands nor reorders a device's lock family).
"""

from __future__ import annotations

import datetime as dt
import random
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent, WsTransport
from tests.agent_sim.enforcement import LockState
from tests.agent_sim.state import StateStore
from tests.agent_sim.usage import UsageReporter
from tests.api.devices.conftest import Household, new_code

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-059", "FR-060", "FR-117", "FR-118")]

TZ = ZoneInfo("Europe/Berlin")
HOUR = dt.timedelta(hours=1)


def stamp(instant: dt.datetime) -> str:
    return instant.astimezone(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def make_agent(
    client: TestClient,
    path: Path,
    clock: FakeClock,
    *,
    skew: dt.timedelta = dt.timedelta(0),
    usage: UsageReporter | None = None,
) -> SimulatedAgent:
    local: Callable[[], dt.datetime] = lambda: clock.now() + skew  # noqa: E731 - the agent's own clock
    return SimulatedAgent(
        HttpTransport(client),
        StateStore(path),
        Computer(f"fp-simcmd-{uuid.uuid4().hex}"),
        ws=WsTransport.over(client),
        rng=random.Random(5),  # noqa: S311 - jitter only
        today=lambda: clock.now().astimezone(TZ).date(),
        clock=local,
        usage=usage,
    )


@pytest.fixture
def agent_path(tmp_path: Path) -> Path:
    return tmp_path / "agent.json"


def enrolled(client: TestClient, home: Household, agent: SimulatedAgent) -> SimulatedAgent:
    agent.enroll(new_code(client, home))
    agent.sync_policy()
    return agent


def issue(client: TestClient, home: Household, agent: SimulatedAgent, kind: str) -> dict[str, Any]:
    response = client.post(
        f"{API}/devices/{agent.state.device_id}/commands",
        json={"type": kind},
        headers=home.session.headers(),
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def status_of(client: TestClient, home: Household, command_id: str) -> str:
    response = client.get(f"{API}/commands/{command_id}", headers=home.session.headers())
    assert response.status_code == 200, response.text
    return str(response.json()["status"])


def deliver_frame(
    kind: str, seq: int, *, server_time: dt.datetime, expires_in: dt.timedelta
) -> dict[str, Any]:
    """A ``command.deliver`` for a command the server does not hold (see the module docstring)."""
    return {
        "type": "command.deliver",
        "id": str(uuid.uuid4()),
        "ts": stamp(server_time),
        "payload": {
            "command_id": str(uuid.uuid4()),
            "seq": seq,
            "type": kind,
            "grant_minutes": 15 if kind == "GRANT_EXTRA_TIME" else None,
            "created_at": stamp(server_time - dt.timedelta(seconds=1)),
            "expires_at": stamp(server_time + expires_in),
            "server_time": stamp(server_time),
        },
    }


def redelivery_of(command: dict[str, Any], server_time: dt.datetime) -> dict[str, Any]:
    return {
        "type": "command.deliver",
        "id": str(uuid.uuid4()),
        "ts": stamp(server_time),
        "payload": {
            "command_id": command["id"],
            "seq": command["seq"],
            "type": command["type"],
            "grant_minutes": command["grant_minutes"],
            "created_at": command["created_at"],
            "expires_at": command["expires_at"],
            "server_time": stamp(server_time),
        },
    }


# ----------------------------------------------------------------------------- rule 4
def test_a_delivered_command_is_acknowledged_executed_and_reported(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    with agent.socket() as sock:
        lock = issue(bclient, home, agent, "LOCK")
        sock.heartbeat()  # bounded: the server pushes before it answers the heartbeat
    assert agent.executions == [lock["id"]]
    assert status_of(bclient, home, lock["id"]) == "EXECUTED"
    stored = StateStore(agent_path).load()
    assert stored.command_results[lock["id"]]["outcome"] == "EXECUTED"
    assert stored.lock_command is True


def test_a_heartbeat_listed_command_is_executed_and_reported_over_rest(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    grant = issue(bclient, home, agent, "GRANT_EXTRA_TIME")
    agent.heartbeat()
    assert agent.executions == [grant["id"]]
    assert status_of(bclient, home, grant["id"]) == "EXECUTED"


# ----------------------------------------------------------------------------- rule 1
def test_a_redelivered_command_resends_its_stored_result_and_runs_once(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    with agent.socket() as sock:
        lock = issue(bclient, home, agent, "LOCK")
        sock.heartbeat()
        stored = dict(agent.state.command_results[lock["id"]])
        assert sock.handle(redelivery_of(lock, fake_clock.now())) == "result-resent"
    assert agent.executions == [lock["id"]]
    assert agent.state.command_results[lock["id"]] == stored
    assert status_of(bclient, home, lock["id"]) == "EXECUTED"


def test_a_lost_heartbeat_response_lists_the_command_again_and_it_runs_once(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    lock = issue(bclient, home, agent, "LOCK")
    agent.heartbeat(lose_response=True)  # the server marked it DELIVERED; the agent saw nothing
    assert status_of(bclient, home, lock["id"]) == "DELIVERED"
    agent.heartbeat()
    agent.heartbeat()
    assert agent.executions == [lock["id"]]
    assert status_of(bclient, home, lock["id"]) == "EXECUTED"


# ----------------------------------------------------------------------------- rule 3
def test_a_lower_lock_family_seq_fails_superseded_on_device(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    with agent.socket() as sock:
        unlock = issue(bclient, home, agent, "UNLOCK")
        sock.heartbeat()
        late = deliver_frame(
            "LOCK", unlock["seq"] - 1, server_time=fake_clock.now(), expires_in=HOUR
        )
        assert sock.handle(late) == "failed-SUPERSEDED_ON_DEVICE"
    result = agent.state.command_results[late["payload"]["command_id"]]
    assert (result["outcome"], result["failure_code"]) == ("FAILED", "SUPERSEDED_ON_DEVICE")
    assert agent.executions == [unlock["id"]]
    assert agent.state.lock_command is False


# ----------------------------------------------------------------------------- rule 2
def test_an_overdue_command_fails_expired_on_device(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    with agent.socket() as sock:
        overdue = deliver_frame(
            "LOCK", 99, server_time=fake_clock.now(), expires_in=dt.timedelta(0)
        )  # server_time at expires_at
        assert sock.handle(overdue) == "failed-EXPIRED_ON_DEVICE"
    result = agent.state.command_results[overdue["payload"]["command_id"]]
    assert (result["outcome"], result["failure_code"]) == ("FAILED", "EXPIRED_ON_DEVICE")
    assert agent.executions == []
    assert agent.state.lock_command is False


def test_expiry_uses_the_server_time_offset_not_the_local_clock(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    # The agent's clock is an hour slow: without the offset it would still run the command.
    slow = make_agent(bclient, agent_path, fake_clock, skew=-HOUR)
    agent = enrolled(bclient, home, slow)
    agent.defer_execution = True
    with agent.socket() as sock:
        lock = issue(bclient, home, agent, "LOCK")
        sock.heartbeat()  # acknowledged and queued
        assert status_of(bclient, home, lock["id"]) == "ACKNOWLEDGED"
        fake_clock.advance(minutes=11)
        assert sock.run_queued() == ["failed-EXPIRED_ON_DEVICE"]
    assert agent.executions == []
    assert agent.state.command_results[lock["id"]]["failure_code"] == "EXPIRED_ON_DEVICE"


def test_a_fast_local_clock_does_not_expire_a_fresh_command(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    # An hour fast: without the offset every 10-minute command would look overdue.
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock, skew=HOUR))
    with agent.socket() as sock:
        lock = issue(bclient, home, agent, "LOCK")
        sock.heartbeat()
    assert agent.executions == [lock["id"]]
    assert status_of(bclient, home, lock["id"]) == "EXECUTED"


# ----------------------------------------------------------------------------- §6.5
def test_command_cancelled_drops_a_queued_command(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    agent.defer_execution = True
    with agent.socket() as sock:
        lock = issue(bclient, home, agent, "LOCK")
        sock.heartbeat()  # acknowledged and queued
        unlock = issue(bclient, home, agent, "UNLOCK")  # supersedes it: command.cancelled
        sock.heartbeat()
        assert [c["command_id"] for c in agent.state.command_queue] == [unlock["id"]]
        assert sock.run_queued() == ["executed"]
    assert agent.executions == [unlock["id"]]
    assert lock["id"] not in agent.state.command_results
    assert status_of(bclient, home, lock["id"]) == "SUPERSEDED"
    assert agent.state.command_queue == []


# ----------------------------------------------------------------------------- semantics
def test_a_lock_keeps_exemptions_and_survives_a_restart_and_a_lost_connection(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    with agent.socket() as sock:
        issue(bclient, home, agent, "LOCK")
        sock.heartbeat()
    # The connection is gone; the agent restarts from its local state.
    restarted = make_agent(bclient, agent_path, fake_clock)
    policy = restarted.enforced_policy()
    assert policy is not None
    exempted = next(e["value"] for e in policy["exemptions"] if e["kind"] == "DOMAIN")
    state = LockState(lock_command=restarted.state.lock_command)
    assert restarted.decide_host(exempted, state).allowed
    blocked = restarted.decide_host("learn.example", state)
    assert (blocked.allowed, blocked.kind) == (False, "LOCK_COMMAND")


def test_unlock_inside_a_restricted_slot_stays_restricted(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock))
    with agent.socket() as sock:
        for kind in ("LOCK", "UNLOCK"):
            issue(bclient, home, agent, kind)
            sock.heartbeat()
    assert agent.state.lock_command is False
    state = LockState(lock_command=False, schedule_restricted=True)
    blocked = agent.decide_host("learn.example", state)
    assert (blocked.allowed, blocked.kind) == (False, "SCHEDULE_OR_QUOTA")


def test_an_executed_grant_extends_the_quota_for_that_day_only(
    bclient: TestClient, home: Household, fake_clock: FakeClock, agent_path: Path
) -> None:
    usage = UsageReporter(fake_clock.now, "Europe/Berlin")
    agent = enrolled(bclient, home, make_agent(bclient, agent_path, fake_clock, usage=usage))
    usage.add(600)
    assert agent.remaining_today_sec() == 180 * 60 - 600  # Sunday: the weekend quota
    with agent.socket() as sock:
        for _ in range(2):  # no cap
            issue(bclient, home, agent, "GRANT_EXTRA_TIME")
            sock.heartbeat()
    assert agent.remaining_today_sec() == 180 * 60 - 600 + 2 * 900
    fake_clock.advance(days=1)  # Monday: a new day, without the grants
    assert agent.remaining_today_sec() == 120 * 60
