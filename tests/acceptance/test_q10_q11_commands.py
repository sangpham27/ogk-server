"""Quickstart Q10 and Q11 as user journeys (task T154; US6.1 - US6.20; Contract Pack v1.5.0,
``issueCommand`` / ``listDeviceCommands`` / ``getCommand``, websocket-protocol §5.3, §5.4, §6.4,
§6.5, agent-sync-protocol §6).

A parent locks, unlocks or grants 15 minutes to one of their ACTIVE devices. Each journey is red
until the **last** GREEN task it needs (tasks.md, group (a)):

- route-only journeys (404, 409, admin 403, 503, 429, idempotent replay, list paging) → T164;
- ``DELIVERED`` never shown as ``EXECUTED`` → T165;
- revoke closes open commands → T166;
- LOCK and GRANT expiry → T378;
- retention → T167;
- journeys that need the simulated agent to reach ``EXECUTED`` or ``FAILED`` → T168.

The simulated agent's command handling is T168. These journeys use the interface it adds:

- ``AgentSocket.pump()`` handles ``command.deliver`` (ack, execute, result) and
  ``command.cancelled``;
- ``SimulatedAgent.heartbeat()`` handles the REST heartbeat's ``commands`` list the same way,
  with ``lose_response=True`` dropping the response after the server answered;
- ``agent.state.command_results`` (the stored result per command id, persisted),
  ``agent.state.lock_command`` (persisted), ``agent.executions`` (ids actually executed, in
  order) and ``agent.fail_next_with`` (the failure code of the next execution, for tests).

Contract and edge details are in the contract tests (T155, T156), the delivery tests (T158,
T376) and the domain tests (T157).
"""

from __future__ import annotations

import datetime as dt
import json
import random
import sqlite3
import uuid
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API, PASSWORD, Session, sign_in
from tests.acceptance.test_q05_q07_policies import content, error_code, no_address_client, publish
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent, WsTransport
from tests.agent_sim.enforcement import LockState
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import (
    Household,
    audit_entries,
    new_code,
    remove,
    revoke,
    security_events,
)

pytestmark = pytest.mark.req(
    "FR-056",
    "FR-057",
    "FR-058",
    "FR-059",
    "FR-060",
    "FR-061",
    "FR-062",
    "FR-115",
    "FR-116",
    "FR-117",
    "FR-118",
    "FR-119",
    "FR-120",
    "FR-121",
)

TZ = ZoneInfo("Europe/Berlin")  # the child's time zone (tests._support.accounts.create_child)
OPEN = {"PENDING", "DELIVERED", "ACKNOWLEDGED"}


# ----------------------------------------------------------------------------- helpers
def issue(
    client: TestClient,
    session: Session,
    device_id: str,
    kind: str,
    *,
    key: str | None = None,
) -> Any:
    headers = session.headers()
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(f"{API}/devices/{device_id}/commands", json={"type": kind}, headers=headers)


def issued(client: TestClient, household: Household, device_id: str, kind: str) -> dict[str, Any]:
    response = issue(client, household.session, device_id, kind)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def command(client: TestClient, household: Household, command_id: str) -> dict[str, Any]:
    response = client.get(f"{API}/commands/{command_id}", headers=household.session.headers())
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def status_of(client: TestClient, household: Household, command_id: str) -> str:
    return str(command(client, household, command_id)["status"])


def listing(client: TestClient, session: Session, device_id: str, **params: Any) -> Any:
    return client.get(
        f"{API}/devices/{device_id}/commands", params=params, headers=session.headers()
    )


def new_agent(client: TestClient, path: Path, clock: FakeClock) -> SimulatedAgent:
    return SimulatedAgent(
        HttpTransport(client),
        StateStore(path),
        Computer(f"fp-cmd-{uuid.uuid4().hex}"),
        ws=WsTransport.over(client),
        rng=random.Random(11),  # noqa: S311 - jitter only
        today=lambda: clock.now().astimezone(TZ).date(),
    )


def enrolled(
    client: TestClient, household: Household, path: Path, clock: FakeClock
) -> SimulatedAgent:
    agent = new_agent(client, path, clock)
    agent.enroll(new_code(client, household))
    agent.sync_policy()
    return agent


def device_of(agent: SimulatedAgent) -> str:
    assert agent.state.device_id is not None
    return agent.state.device_id


def run_until_done(sock: Any, agent: SimulatedAgent, command_id: str) -> None:
    """Handle server messages until the agent holds a result for ``command_id``."""
    for _ in range(20):
        if command_id in agent.state.command_results:
            return
        sock.pump()
    raise AssertionError(f"command {command_id} was never completed by the agent")


def device_view(client: TestClient, household: Household, device_id: str) -> dict[str, Any]:
    response = client.get(f"{API}/devices/{device_id}", headers=household.session.headers())
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def next_local_midnight(instant: dt.datetime) -> dt.datetime:
    local = instant.astimezone(TZ)
    following = (local + dt.timedelta(days=1)).date()
    return dt.datetime.combine(following, dt.time(0), tzinfo=TZ).astimezone(dt.UTC)


def parse(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def command_rows(db: sqlite3.Connection, device_id: str) -> int:
    query = "SELECT count(*) FROM remote_commands WHERE device_id = ?"
    return int(db.execute(query, (device_id,)).fetchone()[0])


# ----------------------------------------------------------------------------- A. issuing
@pytest.mark.red(story="US6", task="T168")
@pytest.mark.req("SC-004")
def test_us6_1_9_each_type_is_executed_on_a_connected_agent(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    device_id = device_of(agent)
    with agent.socket() as sock:
        for kind in ("LOCK", "UNLOCK", "GRANT_EXTRA_TIME"):
            created = issued(bclient, home, device_id, kind)
            # US6.1: created PENDING, numbered per device, with its expiry and owner.
            assert created["status"] == "PENDING"
            assert created["origin"] == "PARENT"
            assert created["grant_minutes"] == (15 if kind == "GRANT_EXTRA_TIME" else None)
            run_until_done(sock, agent, created["id"])
            # US6.9: reported only from the agent's result, each step timed in order.
            done = command(bclient, home, created["id"])
            assert done["status"] == "EXECUTED"
            assert done["failure_code"] is None
            steps = [done["delivered_at"], done["acknowledged_at"], done["completed_at"]]
            assert None not in steps
            assert steps == sorted(steps)
    assert len(agent.executions) == len(set(agent.executions)) == 3


def test_us6_2_7_another_household_and_an_administrator_are_refused(  # noqa: PLR0917 - fixtures
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    admin: Session,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    device_id = device_of(agent)
    created = issued(bclient, home, device_id, "LOCK")
    # US6.2: another household cannot see that the device or the command exists.
    assert issue(bclient, neighbour.session, device_id, "LOCK").status_code == 404
    assert listing(bclient, neighbour.session, device_id).status_code == 404
    foreign = bclient.get(f"{API}/commands/{created['id']}", headers=neighbour.session.headers())
    assert foreign.status_code == 404
    # US6.7: an administrator can neither issue, list nor read commands.
    assert issue(bclient, admin, device_id, "LOCK").status_code == 403
    assert listing(bclient, admin, device_id).status_code == 403
    read = bclient.get(f"{API}/commands/{created['id']}", headers=admin.headers())
    assert read.status_code == 403
    assert command_rows(db, device_id) == 1


def test_us6_3_revoke_and_removal_close_open_commands_and_refuse_new_ones(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    revoked = enrolled(bclient, home, tmp_path / "revoked.json", fake_clock)
    removed = enrolled(bclient, home, tmp_path / "removed.json", fake_clock)
    pending = issued(bclient, home, device_of(revoked), "LOCK")
    grant = issued(bclient, home, device_of(removed), "GRANT_EXTRA_TIME")

    assert revoke(bclient, home, device_of(revoked)).status_code == 200
    assert remove(bclient, home, device_of(removed)).status_code in (200, 204)

    # US6.3: closed in the revoke's own change, never delivered afterwards.
    assert status_of(bclient, home, pending["id"]) == "EXPIRED"
    assert status_of(bclient, home, grant["id"]) == "EXPIRED"
    for agent in (revoked, removed):
        refused = issue(bclient, home.session, device_of(agent), "UNLOCK")
        assert (refused.status_code, error_code(refused)) == (409, "CONFLICT")


def test_us6_4_each_issue_is_audited_and_needs_the_client_address(  # noqa: PLR0917 - fixtures
    business_app: Any,
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    device_id = device_of(agent)
    created = issued(bclient, home, device_id, "LOCK")
    records = audit_entries(db, "COMMAND_ISSUED")
    assert len(records) == 1
    record = records[0]
    assert record["actor_type"] == "PARENT"
    assert record["source_ip_enc"] is not None
    # R-75: the target is the device; the values name the command and its type only.
    assert record["target_type"] == "DEVICE"
    assert str(uuid.UUID(str(record["target_id"]))) == device_id
    assert json.loads(record["new_value"]) == {"command_id": created["id"], "type": "LOCK"}

    # FR-121: without a client address nothing is created.
    with no_address_client(business_app) as blind:
        refused = issue(blind, home.session, device_id, "UNLOCK")
    assert (refused.status_code, error_code(refused)) == (503, "CLIENT_ADDRESS_UNAVAILABLE")
    assert command_rows(db, device_id) == 1
    assert len(audit_entries(db, "COMMAND_ISSUED")) == 1


def test_us6_5_the_eleventh_command_in_a_minute_is_rate_limited(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    other = enrolled(bclient, home, tmp_path / "other.json", fake_clock)
    for _ in range(10):
        issued(bclient, home, device_of(agent), "GRANT_EXTRA_TIME")
    limited = issue(bclient, home.session, device_of(agent), "GRANT_EXTRA_TIME")
    assert (limited.status_code, error_code(limited)) == (429, "RATE_LIMITED")
    assert int(limited.headers["Retry-After"]) >= 1
    assert command_rows(db, device_of(agent)) == 10
    # Another device of the same household is not affected.
    issued(bclient, home, device_of(other), "LOCK")
    fake_clock.advance(seconds=61)
    issued(bclient, home, device_of(agent), "GRANT_EXTRA_TIME")


def test_us6_6_a_repeated_request_with_the_same_key_creates_one_command(
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    device_id = device_of(agent)
    key = str(uuid.uuid4())
    first = issue(bclient, home.session, device_id, "LOCK", key=key)
    again = issue(bclient, home.session, device_id, "LOCK", key=key)
    assert first.status_code == 201, first.text
    assert again.status_code == 200
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["id"] == first.json()["id"]
    reused = issue(bclient, home.session, device_id, "UNLOCK", key=key)
    assert (reused.status_code, error_code(reused)) == (422, "IDEMPOTENCY_KEY_REUSED")
    assert command_rows(db, device_id) == 1


# ----------------------------------------------------------------------------- B. status
def test_us6_8_a_delivered_command_is_never_shown_executed(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    assert agent.state.access_token is not None
    headers = {"Authorization": f"Bearer {agent.state.access_token}"}
    with bclient.websocket_connect(f"{API}/device/ws", headers=headers) as ws:
        assert ws.receive_json()["type"] == "hello"
        created = issued(bclient, home, device_of(agent), "LOCK")
        # A heartbeat right after: its reply bounds the wait, so a missing push fails, never hangs.
        ping = str(uuid.uuid4())
        ws.send_json({"type": "heartbeat", "id": ping, "ts": "x", "payload": {}})
        frames = []
        while not frames or frames[-1].get("type") == "command.deliver":
            frames.append(ws.receive_json())
        delivered = [f for f in frames if f["type"] == "command.deliver"]
        assert len(delivered) == 1, [f["type"] for f in frames]
        (frame,) = delivered
        assert frame["payload"]["command_id"] == created["id"]
        assert set(frame["payload"]) == {
            "command_id",
            "seq",
            "type",
            "grant_minutes",
            "created_at",
            "expires_at",
            "server_time",
        }  # nothing names the parent (FR-121)
        # The heartbeat's reply came after the push: the delivery mark is written by then.
        assert status_of(bclient, home, created["id"]) == "DELIVERED"


@pytest.mark.red(story="US6", task="T168")
def test_us6_10_a_failure_keeps_only_its_code(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    agent.fail_next_with = "ENFORCEMENT_ERROR"
    with agent.socket() as sock:
        created = issued(bclient, home, device_of(agent), "LOCK")
        run_until_done(sock, agent, created["id"])
    done = command(bclient, home, created["id"])
    assert (done["status"], done["failure_code"]) == ("FAILED", "ENFORCEMENT_ERROR")
    assert done["completed_at"] is not None


def test_us6_11_the_list_is_newest_first_in_pages(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    device_id = device_of(agent)
    ids = []
    for _ in range(3):
        ids.append(issued(bclient, home, device_id, "GRANT_EXTRA_TIME")["id"])
        fake_clock.advance(seconds=1)
    first = listing(bclient, home.session, device_id, limit=2)
    assert first.status_code == 200, first.text
    page = first.json()
    assert [c["id"] for c in page["items"]] == ids[:0:-1]
    assert page["next_cursor"] is not None
    rest = listing(bclient, home.session, device_id, limit=2, cursor=page["next_cursor"]).json()
    assert [c["id"] for c in rest["items"]] == ids[:1]
    assert rest["next_cursor"] is None
    for item in page["items"] + rest["items"]:
        assert {"status", "delivered_at", "acknowledged_at", "completed_at"} <= set(item)


# ----------------------------------------------------------------------------- C. delivery
@pytest.mark.red(story="US6", task="T168")
@pytest.mark.req("SC-027")
def test_us6_12_a_command_delivered_twice_is_executed_once(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    created = issued(bclient, home, device_of(agent), "LOCK")
    # The server marked it DELIVERED, but the agent never saw the answer.
    agent.heartbeat(lose_response=True)
    assert status_of(bclient, home, created["id"]) == "DELIVERED"
    agent.heartbeat()  # listed again: executed now
    agent.heartbeat()  # acknowledged: no longer listed
    with agent.socket() as sock:
        sock.heartbeat()  # nothing is re-sent after the acknowledgement
    assert agent.executions == [created["id"]]
    assert status_of(bclient, home, created["id"]) == "EXECUTED"


@pytest.mark.red(story="US6", task="T168")
@pytest.mark.req("SC-028")
def test_us6_13_a_pending_command_survives_a_restart_and_is_delivered_on_reconnect(  # noqa: PLR0917 - fixtures
    settings: Any,
    fast_hasher: Any,
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    tmp_path: Path,
) -> None:
    from ogk.bootstrap import build_container  # noqa: PLC0415
    from ogk.main import create_app  # noqa: PLC0415

    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    created = issued(bclient, home, device_of(agent), "LOCK")
    assert status_of(bclient, home, created["id"]) == "PENDING"

    restarted = create_app(
        settings, build_container(settings, clock=fake_clock, hasher=fast_hasher), start_jobs=False
    )
    with TestClient(restarted, base_url="https://testserver") as client:
        again = new_agent(client, tmp_path / "agent.json", fake_clock)  # same local state
        with again.socket() as sock:
            run_until_done(sock, again, created["id"])
        assert status_of(client, home, created["id"]) == "EXECUTED"
    assert again.executions == [created["id"]]


@pytest.mark.req("SC-029")
def test_us6_14_unexecuted_commands_expire_and_a_late_result_is_not_applied(  # noqa: PLR0917 - fixtures
    business_app: Any,
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    device_id = device_of(agent)
    lock = issued(bclient, home, device_id, "LOCK")
    grant = issued(bclient, home, device_id, "GRANT_EXTRA_TIME")
    assert parse(lock["expires_at"]) == parse(lock["created_at"]) + dt.timedelta(minutes=10)
    assert parse(grant["expires_at"]) == next_local_midnight(parse(grant["created_at"]))

    fake_clock.advance(minutes=10, seconds=1)
    assert business_app.state.container.jobs.run_once("expire_commands")
    assert status_of(bclient, home, lock["id"]) == "EXPIRED"
    assert status_of(bclient, home, grant["id"]) == "PENDING"

    # A late result changes nothing and is recorded as a security event.
    assert agent.state.access_token is not None
    late = bclient.post(
        f"{API}/device/commands/{lock['id']}/results",
        json={
            "outcome": "EXECUTED",
            "executed_at": fake_clock.now().isoformat(),
            "failure_code": None,
        },
        headers={"Authorization": f"Bearer {agent.state.access_token}"},
    )
    assert (late.status_code, late.json()["status"]) == (200, "EXPIRED")
    assert len(security_events(db, "LATE_COMMAND_RESULT")) == 1

    fake_clock.set(next_local_midnight(parse(grant["created_at"])) + dt.timedelta(seconds=1))
    # Hours later the parent signs in again (the earlier session has timed out).
    again = Household(sign_in(business_app, "parent@example.test", PASSWORD), home.child_id)
    assert status_of(bclient, again, grant["id"]) == "EXPIRED"  # lazily, before the job runs
    beat = agent.device_request("POST", "/device/heartbeats", json_body=agent.heartbeat_body())
    assert beat.json()["commands"] == []  # never delivered afterwards


@pytest.mark.red(story="US6", task="T168")
def test_us6_15_an_offline_lock_then_unlock_delivers_only_the_newer(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    device_id = device_of(agent)
    grant = issued(bclient, home, device_id, "GRANT_EXTRA_TIME")
    lock = issued(bclient, home, device_id, "LOCK")
    unlock = issued(bclient, home, device_id, "UNLOCK")
    assert status_of(bclient, home, lock["id"]) == "SUPERSEDED"
    assert status_of(bclient, home, grant["id"]) == "PENDING"  # never superseded
    agent.heartbeat()
    assert agent.executions == [grant["id"], unlock["id"]]
    assert status_of(bclient, home, unlock["id"]) == "EXECUTED"
    assert status_of(bclient, home, lock["id"]) == "SUPERSEDED"


# ----------------------------------------------------------------------------- D, E. semantics
@pytest.mark.red(story="US6", task="T168")
def test_us6_16_19_a_lock_keeps_exemptions_and_survives_an_agent_restart(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    policy = agent.enforced_policy()
    assert policy is not None
    exempted = next(e["value"] for e in policy["exemptions"] if e["kind"] == "DOMAIN")
    with agent.socket() as sock:
        lock = issued(bclient, home, device_of(agent), "LOCK")
        run_until_done(sock, agent, lock["id"])
    assert agent.state.lock_command is True
    state = LockState(lock_command=agent.state.lock_command)
    assert agent.decide_host(exempted, state).allowed
    blocked = agent.decide_host("learn.example", state)
    assert (blocked.allowed, blocked.kind) == (False, "LOCK_COMMAND")
    # The lock survives an agent restart and a lost connection.
    restarted = new_agent(bclient, tmp_path / "agent.json", fake_clock)
    assert restarted.state.lock_command is True


@pytest.mark.red(story="US6", task="T168")
def test_us6_17_unlock_keeps_a_schedule_restriction(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    device_id = device_of(agent)
    with agent.socket() as sock:
        for kind in ("LOCK", "UNLOCK"):
            created = issued(bclient, home, device_id, kind)
            run_until_done(sock, agent, created["id"])
    assert agent.state.lock_command is False
    # Inside a restricted slot the device stays restricted, and the parent sees it.
    restricted = LockState(lock_command=agent.state.lock_command, schedule_restricted=True)
    blocked = agent.decide_host("learn.example", restricted)
    assert (blocked.allowed, blocked.kind) == (False, "SCHEDULE_OR_QUOTA")
    agent.heartbeat(state="SCHEDULE_LOCKED")
    assert device_view(bclient, home, device_id)["connectivity"]["reported_state"] == (
        "SCHEDULE_LOCKED"
    )


@pytest.mark.red(story="US6", task="T168")
def test_us6_18_each_executed_grant_adds_15_minutes_for_the_day(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    assert (
        publish(bclient, home, 1, content(weekday_quota_min=60, weekend_quota_min=60)).status_code
        == 201
    )
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    device_id = device_of(agent)
    agent.heartbeat(used_sec=600)
    before = device_view(bclient, home, device_id)["connectivity"]["remaining_today_sec"]
    assert before == 3600 - 600
    with agent.socket() as sock:
        for _ in range(2):  # grants add up: no daily cap
            created = issued(bclient, home, device_id, "GRANT_EXTRA_TIME")
            run_until_done(sock, agent, created["id"])
    after = device_view(bclient, home, device_id)["connectivity"]["remaining_today_sec"]
    assert after == before + 2 * 900
    pending = issued(bclient, home, device_id, "GRANT_EXTRA_TIME")  # not executed: no effect
    assert status_of(bclient, home, pending["id"]) in OPEN
    assert device_view(bclient, home, device_id)["connectivity"]["remaining_today_sec"] == after


# ----------------------------------------------------------------------------- F. retention
def test_us6_20_terminal_commands_are_deleted_after_90_days(  # noqa: PLR0917 - fixtures
    business_app: Any,
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
) -> None:
    agent = enrolled(bclient, home, tmp_path / "agent.json", fake_clock)
    device_id = device_of(agent)
    old = issued(bclient, home, device_id, "LOCK")
    fake_clock.advance(minutes=11)
    assert business_app.state.container.jobs.run_once("expire_commands")
    assert status_of(bclient, home, old["id"]) == "EXPIRED"
    fake_clock.advance(days=80)
    home = Household(sign_in(business_app, "parent@example.test", PASSWORD), home.child_id)
    recent = issued(bclient, home, device_id, "GRANT_EXTRA_TIME")  # ends 80 days later
    fake_clock.advance(days=11)  # the old command ended 91 days ago
    assert business_app.state.container.jobs.run_once("retention_operational")
    home = Household(sign_in(business_app, "parent@example.test", PASSWORD), home.child_id)
    gone = bclient.get(f"{API}/commands/{old['id']}", headers=home.session.headers())
    assert gone.status_code == 404
    assert command(bclient, home, recent["id"])["id"] == recent["id"]
    assert command_rows(db, device_id) == 1
