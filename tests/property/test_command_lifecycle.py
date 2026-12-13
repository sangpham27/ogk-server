"""A command's life is forward-only and runs at most once (task T383, lock-in; SC-027; FR-059,
FR-060, FR-062, FR-115, FR-119; research R-72, R-76).

Hypothesis draws interleavings of: issuing a command of each type, the agent's REST heartbeat
(it acknowledges, executes and reports what is listed; or the response is lost after the server
answered), a stray acknowledgement or result for any command, the clock moving on with the
``expire_commands`` job, and a parent revoke. After every step:

- a terminal command never changes again (no second terminal move);
- ``EXECUTED`` only after an ``EXECUTED`` result was sent for that command;
- a heartbeat never lists a command that was terminal before it, and ``delivered_at`` is never
  after ``completed_at``;
- the simulated agent executes each command at most once.
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from tests._support.accounts import API, PASSWORD, sign_in
from tests.agent_sim.client import AgentRevoked, Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, new_code, revoke

pytestmark = [pytest.mark.integration, pytest.mark.req("SC-027", "FR-059", "FR-060", "FR-062")]

TZ = ZoneInfo("Europe/Berlin")
TERMINAL = {"EXECUTED", "FAILED", "EXPIRED", "SUPERSEDED"}
KINDS = ("LOCK", "UNLOCK", "GRANT_EXTRA_TIME")
index = st.integers(min_value=0, max_value=20)
operation = st.one_of(
    st.tuples(st.just("issue"), st.sampled_from(KINDS)),
    st.tuples(st.just("heartbeat"), st.booleans()),
    st.tuples(st.just("ack"), index),
    st.tuples(st.just("result"), index, st.sampled_from(("EXECUTED", "FAILED"))),
    st.tuples(st.just("advance"), st.sampled_from((1, 11))),
    st.just(("revoke",)),
)


@pytest.fixture
def business_app(
    settings: Settings,
    migrated_db: Any,
    fake_clock: FakeClock,
    fast_hasher: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    """The business application with room for every example's enrollment."""
    import ogk.modules.devices.application.services as device_services  # noqa: PLC0415
    from ogk.bootstrap import build_container  # noqa: PLC0415
    from ogk.main import create_app  # noqa: PLC0415

    monkeypatch.setattr(device_services, "ENROLLMENT_LIMIT", 10_000)
    return create_app(
        settings,
        build_container(settings, clock=fake_clock, hasher=fast_hasher),
        start_jobs=False,
    )


class World:
    """One example: a fresh device and its agent, and what the agent and the steps sent."""

    def __init__(  # noqa: PLR0917 - the example's fixtures
        self,
        app: Any,
        client: TestClient,
        home: Household,
        db: sqlite3.Connection,
        clock: FakeClock,
        tmp: Path,
    ) -> None:
        self.app, self.client, self.db, self.clock = app, client, db, clock
        # Earlier examples moved the shared clock on: the fixture's session may have timed out.
        self.home = Household(sign_in(app, "parent@example.test", PASSWORD), home.child_id)
        self.agent = SimulatedAgent(
            HttpTransport(client),
            StateStore(tmp / f"agent-{uuid.uuid4().hex}.json"),
            Computer(f"fp-lifecycle-{uuid.uuid4().hex}"),
            today=lambda: clock.now().astimezone(TZ).date(),
            clock=clock.now,
        )
        self.agent.enroll(new_code(client, self.home))
        assert self.agent.state.device_id is not None
        self.device_id: str = self.agent.state.device_id
        self.ids: list[str] = []
        self.executed_results: set[str] = set()  # EXECUTED results sent, by the agent or a step
        self.revoked = False
        self.listed: list[str] = []
        real = self.agent.process_command

        def recorded(command: dict[str, Any], channel: Any) -> str:
            self.listed.append(str(command["command_id"]))
            return real(command, channel)

        self.agent.process_command = recorded  # type: ignore[method-assign]

    # ------------------------------------------------------------------ reads
    def rows(self) -> dict[str, tuple[Any, ...]]:
        query = (
            "SELECT id, status, delivered_at, completed_at, failure_code, closed_origin"
            " FROM remote_commands WHERE device_id = ?"
        )
        return {r[0]: tuple(r[1:]) for r in self.db.execute(query, (self.device_id,))}

    def session(self) -> Household:
        """The parent signs in again when the session has timed out between steps."""
        probe = self.client.get(
            f"{API}/devices/{self.device_id}", headers=self.home.session.headers()
        )
        if probe.status_code == 401:
            self.home = Household(
                sign_in(self.app, "parent@example.test", PASSWORD), self.home.child_id
            )
        return self.home

    # ------------------------------------------------------------------ steps
    def apply(self, op: tuple[Any, ...]) -> None:
        kind = op[0]
        if kind == "issue":
            self.issue(op[1])
        elif kind == "heartbeat":
            self.heartbeat(lose=op[1])
        elif kind == "ack" and self.ids and not self.revoked:
            command_id = self.ids[op[1] % len(self.ids)]
            self.agent.device_request("POST", f"/device/commands/{command_id}/acknowledgements")
        elif kind == "result" and self.ids and not self.revoked:
            self.result(self.ids[op[1] % len(self.ids)], op[2])
        elif kind == "advance":
            self.clock.advance(minutes=op[1])
            assert self.app.state.container.jobs.run_once("expire_commands")
        elif kind == "revoke" and not self.revoked:
            assert revoke(self.client, self.session(), self.device_id).status_code == 200
            self.revoked = True

    def issue(self, kind: str) -> None:
        household = self.session()
        response = self.client.post(
            f"{API}/devices/{self.device_id}/commands",
            json={"type": kind},
            headers=household.session.headers(),
        )
        if self.revoked:
            assert response.status_code == 409, response.text
            return
        assert response.status_code in {201, 429}, response.text  # 10 per device per minute
        if response.status_code == 201:
            self.ids.append(response.json()["id"])

    def heartbeat(self, *, lose: bool) -> None:
        if self.revoked:
            if self.agent.state.enrolled:  # the first contact after the revoke wipes the agent
                with pytest.raises(AgentRevoked):
                    self.agent.heartbeat()
            return
        terminal_before = {cid for cid, row in self.rows().items() if row[0] in TERMINAL}
        self.listed.clear()
        self.agent.heartbeat(lose_response=lose)
        assert not terminal_before & set(self.listed), "a terminal command was listed"
        for command_id, result in self.agent.state.command_results.items():
            if result["outcome"] == "EXECUTED":
                self.executed_results.add(command_id)

    def result(self, command_id: str, outcome: str) -> None:
        body: dict[str, Any] = {
            "outcome": outcome,
            "executed_at": self.clock.now().isoformat().replace("+00:00", "Z"),
            "failure_code": None if outcome == "EXECUTED" else "ENFORCEMENT_ERROR",
        }
        before = self.rows()[command_id][0]
        response = self.agent.device_request(
            "POST", f"/device/commands/{command_id}/results", json_body=body
        )
        assert response.status_code == 200, response.text
        if outcome == "EXECUTED" and before not in TERMINAL:
            self.executed_results.add(command_id)


@settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(ops=st.lists(operation, min_size=1, max_size=12))
def test_a_commands_life_is_forward_only_and_runs_at_most_once(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    tmp_path: Path,
    ops: list[tuple[Any, ...]],
) -> None:
    world = World(business_app, bclient, home, db, fake_clock, tmp_path)
    terminal: dict[str, tuple[Any, ...]] = {}
    for op in ops:
        world.apply(op)
        for command_id, row in world.rows().items():
            status, delivered_at, completed_at = row[0], row[1], row[2]
            if command_id in terminal:
                assert row == terminal[command_id], ("a second terminal move", op)
            elif status in TERMINAL:
                terminal[command_id] = row
            if status == "EXECUTED":
                assert command_id in world.executed_results, ("EXECUTED without a result", op)
            if delivered_at is not None and completed_at is not None:
                assert delivered_at <= completed_at, ("delivered after its end", op)
        assert len(world.agent.executions) == len(set(world.agent.executions))
