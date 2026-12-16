"""Quickstart Q13 and Q19 as user journeys (task T177; US8.1 - US8.15; Contract Pack v1.7.0,
``requestActivityDeletion``, ``listActivityDeletions``, ``getActivityDeletion``,
``deleteChild``, ``deviceConfirmDeletion``).

Activity data and its privacy records follow their retention; a parent deletes a child's activity
data or the child; server data goes at once; every device is told and confirms, or is closed
``UNCONFIRMABLE`` or revoked; deleted data never returns through late sync or a backup restore.
Each journey is red until the **last** GREEN task it needs (tasks.md, Phase 10, group (a)):

- request routes, refusals and idempotency (US8.3, US8.4) → T189;
- the server deletion of the request (US8.2) → T412;
- REST delivery, confirmation and ``UNCONFIRMABLE`` (US8.5, US8.6) → T193;
- late events and usage, the deletion day (US8.7, US8.8) → T191;
- an online (WebSocket) and an offline simulated agent both confirm (US8.5) → T195;
- the privacy notice (US8.15) → T196.

Unmarked journeys already hold and stay as regressions: a deleted child's device is refused event
uploads with 403 ``DEVICE_DELETION_PENDING`` (status seeded), and an event older than 90 days is
``DISCARDED RETENTION_EXPIRED``. Contract details are in tests/api/privacy/ (T178, T414).
"""

from __future__ import annotations

import datetime as dt
import random
import sqlite3
import uuid
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.acceptance.test_q05_q07_policies import (
    Agent,
    apply,
    enroll_agent,
    error_code,
    fingerprint,
    heartbeat,
    no_address_client,
)
from tests.acceptance.test_q09_events import entry, event, outcomes, stamp, upload
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent, WsTransport
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, audit_entries, new_code, revoke

pytestmark = pytest.mark.req(
    "FR-078",
    "FR-079",
    "FR-079a",
    "FR-080",
    "FR-081",
    "FR-082",
    "FR-083",
    "FR-126",
    "FR-127",
    "FR-128",
    "FR-129",
    "FR-130",
    "FR-131",
    "FR-132",
    "SC-033",
    "SC-034",
    "SC-035",
    "SC-036",
)

TZ = ZoneInfo("Europe/Berlin")  # the child's time zone (tests._support.accounts.create_child)
ROOT = Path(__file__).resolve().parents[2]


# ----------------------------------------------------------------------------- helpers
def request_deletion(
    client: TestClient,
    household: Household,
    child_id: str | None = None,
    *,
    body: dict[str, Any] | None = None,
    key: str | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    sent = dict(headers if headers is not None else household.session.headers())
    if key is not None:
        sent["Idempotency-Key"] = key
    return client.post(
        f"{API}/children/{child_id or household.child_id}/activity-deletions",
        json=body or {},
        headers=sent,
    )


def accepted(client: TestClient, household: Household, **kwargs: Any) -> dict[str, Any]:
    response = request_deletion(client, household, **kwargs)
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def read_deletion(client: TestClient, household: Household, deletion_id: str) -> Any:
    return client.get(
        f"{API}/activity-deletions/{deletion_id}", headers=household.session.headers()
    )


def delete_child(client: TestClient, household: Household, child_id: str | None = None) -> Any:
    return client.delete(
        f"{API}/children/{child_id or household.child_id}", headers=household.session.headers()
    )


def statuses(body: dict[str, Any]) -> dict[str, str]:
    return {d["device_id"]: d["status"] for d in body["devices"]}


def confirm(client: TestClient, agent: Agent, instruction_id: str, clock: FakeClock) -> Any:
    return client.post(
        f"{API}/device/deletion-instructions/{instruction_id}/confirmations",
        json={"deleted_at": stamp(clock.now())},
        headers=agent.headers(),
    )


def refresh(client: TestClient, agent: Agent) -> None:
    """The agent refreshes its tokens (after the clock moved past the access token's life)."""
    state = agent.state
    response = client.post(
        f"{API}/device/tokens/refresh",
        json={
            "device_id": agent.device_id,
            "refresh_token": state.refresh_token,
            "device_fingerprint": state.fingerprint,
        },
    )
    assert response.status_code == 200, response.text
    state.access_token = agent.access_token = response.json()["access_token"]
    state.refresh_token = response.json()["refresh_token"]


def instructions_of(response: Any) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.text
    found: list[dict[str, Any]] = response.json()["deletion_instructions"]
    return found


def run(app: Any, job: str) -> None:
    assert app.state.container.jobs.run_once(job)


def ready(client: TestClient, household: Household) -> tuple[Agent, dict[str, Any]]:
    agent = enroll_agent(client, household, fingerprint())
    return agent, apply(client, agent)


def events_of(db: sqlite3.Connection, child_id: str) -> int:
    query = "SELECT count(*) FROM activity_events WHERE child_id = ?"
    return int(db.execute(query, (child_id,)).fetchone()[0])


def usage_dates(db: sqlite3.Connection, device_id: str) -> set[str]:
    query = "SELECT local_date FROM device_daily_usage WHERE device_id = ?"
    return {str(r[0]) for r in db.execute(query, (device_id,)).fetchall()}


def seed_usage(db: sqlite3.Connection, agent: Agent, child_id: str, day: dt.date) -> None:
    db.execute(
        "INSERT INTO device_daily_usage (device_id, local_date, child_id, used_sec, updated_at)"
        " VALUES (?, ?, ?, 600, '2026-01-01T00:00:00.000000Z')",
        (agent.device_id, day.isoformat(), child_id),
    )


def local_today(clock: FakeClock) -> dt.date:
    return clock.now().astimezone(TZ).date()


def next_local_midnight(clock: FakeClock) -> dt.datetime:
    local = clock.now().astimezone(TZ)
    midnight = dt.datetime.combine(local.date() + dt.timedelta(days=1), dt.time(), TZ)
    return midnight.astimezone(dt.UTC)


def new_sim_agent(client: TestClient, path: Path, clock: FakeClock) -> SimulatedAgent:
    return SimulatedAgent(
        HttpTransport(client),
        StateStore(path),
        Computer(f"fp-del-{uuid.uuid4().hex}"),
        ws=WsTransport.over(client),
        rng=random.Random(13),  # noqa: S311 - jitter only
        today=lambda: clock.now().astimezone(TZ).date(),
    )


# ----------------------------------------------------------------------------- A. retention
def test_us8_1_usage_tombstones_and_requests_follow_their_retention(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    agent, _ = ready(bclient, home)
    today = fake_clock.now().date()
    seed_usage(db, agent, home.child_id, today - dt.timedelta(days=92))
    seed_usage(db, agent, home.child_id, today - dt.timedelta(days=90))
    done = accepted(bclient, home)  # all data; the only device confirms below
    (instruction,) = instructions_of(heartbeat(bclient, agent, fake_clock))
    assert confirm(bclient, agent, instruction["instruction_id"], fake_clock).status_code == 200
    run(business_app, "privacy_deletions")

    # 92 days: today's usage row goes once every time zone's day ended more than 90 days ago
    # (R-95: ``local_date < today_utc - 91 days``). The parent's session has expired by then, so
    # the request is looked up in the database.
    fake_clock.advance(days=92)
    run(business_app, "retention_activity")
    run(business_app, "retention_privacy")
    assert usage_dates(db, agent.device_id) == set()
    query = "SELECT count(*) FROM data_deletion_requests WHERE id = ?"
    assert db.execute(query, (done["id"],)).fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM deletion_tombstones").fetchone()[0] == 0


# ----------------------------------------------------------------------------- B. requests
def test_us8_2_events_and_past_usage_go_at_once_and_today_stays_while_today(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    agent, document = ready(bclient, home)
    yesterday = local_today(fake_clock) - dt.timedelta(days=1)
    seed_usage(db, agent, home.child_id, yesterday)
    assert heartbeat(bclient, agent, fake_clock, used_sec=900).status_code == 200
    sent = upload(bclient, agent, [entry(event(agent, document, fake_clock))])
    assert set(outcomes(sent).values()) == {("ACCEPTED", None)}

    body = accepted(bclient, home)
    assert (body["server_status"], statuses(body)) == ("IN_PROGRESS", {agent.device_id: "PENDING"})
    run(business_app, "privacy_deletions")

    assert events_of(db, home.child_id) == 0
    assert usage_dates(db, agent.device_id) == {local_today(fake_clock).isoformat()}
    final = read_deletion(bclient, home, body["id"]).json()
    assert final["server_status"] == "COMPLETED"


def test_us8_3_other_households_admins_and_requests_without_an_address_are_refused(  # noqa: PLR0917
    business_app: Any, bclient: TestClient, home: Household, neighbour: Household, admin: Any,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    # Positive control on the same route: the owner's request is accepted.
    mine = accepted(bclient, home)
    assert read_deletion(bclient, home, mine["id"]).status_code == 200

    other = request_deletion(bclient, neighbour, home.child_id)
    assert other.status_code == 404
    assert read_deletion(bclient, neighbour, mine["id"]).status_code == 404
    as_admin = request_deletion(bclient, home, headers=admin.headers())
    assert as_admin.status_code == 403

    before = len(audit_entries(db, "ACTIVITY_DELETION_REQUESTED"))
    no_peer = no_address_client(business_app)
    refused = request_deletion(no_peer, home)
    assert (refused.status_code, error_code(refused)) == (503, "CLIENT_ADDRESS_UNAVAILABLE")
    assert len(audit_entries(db, "ACTIVITY_DELETION_REQUESTED")) == before

    (record,) = audit_entries(db, "ACTIVITY_DELETION_REQUESTED")
    assert record["actor_type"] == "PARENT"
    assert record["source_ip_enc"] is not None


def test_us8_4_the_same_key_returns_the_same_request(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    key = str(uuid.uuid4())
    first = accepted(bclient, home, key=key)
    again = request_deletion(bclient, home, key=key)
    assert again.status_code == 200, again.text
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["id"] == first["id"]
    assert db.execute("SELECT count(*) FROM data_deletion_requests").fetchone()[0] == 1

    separate = accepted(bclient, home)
    assert separate["id"] != first["id"]


# ----------------------------------------------------------------------------- C. instructions
def test_us8_5_6_instructions_are_delivered_until_confirmed_or_unconfirmable(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    kept, _ = ready(bclient, home)
    gone, _ = ready(bclient, home)
    body = accepted(bclient, home)
    assert statuses(body) == {kept.device_id: "PENDING", gone.device_id: "PENDING"}

    listed = instructions_of(heartbeat(bclient, kept, fake_clock))
    assert [i["deletion_request_id"] for i in listed] == [body["id"]]
    assert listed[0]["scope"] == "ACTIVITY"
    assert instructions_of(heartbeat(bclient, kept, fake_clock)) == listed  # re-sent
    instruction = listed[0]["instruction_id"]
    assert confirm(bclient, kept, instruction, fake_clock).status_code == 200
    assert confirm(bclient, kept, instruction, fake_clock).status_code == 200  # harmless repeat
    assert instructions_of(heartbeat(bclient, kept, fake_clock)) == []

    assert revoke(bclient, home, gone.device_id).status_code == 200
    final = statuses(read_deletion(bclient, home, body["id"]).json())
    assert final == {kept.device_id: "CONFIRMED", gone.device_id: "UNCONFIRMABLE"}


@pytest.mark.red(story="US8", task="T195")
def test_us8_5_an_online_and_an_offline_agent_both_confirm(
    bclient: TestClient, home: Household, fake_clock: FakeClock, tmp_path: Path
) -> None:
    online = new_sim_agent(bclient, tmp_path / "online.json", fake_clock)
    offline = new_sim_agent(bclient, tmp_path / "offline.json", fake_clock)
    for agent in (online, offline):
        agent.enroll(new_code(bclient, home))
        agent.sync_policy()
    with online.socket() as sock:
        body = accepted(bclient, home)
        # Each heartbeat gets its reply, handling any deletion.instruction posted before it,
        # so the journey never waits on a frame that is not coming.
        for _ in range(3):
            sock.heartbeat()
    offline.heartbeat()  # reconnects: the REST heartbeat lists the instruction

    final = statuses(read_deletion(bclient, home, body["id"]).json())
    assert set(final.values()) == {"CONFIRMED"}


# ----------------------------------------------------------------------------- D. no return
def test_us8_7_8_late_events_and_usage_never_come_back(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    agent, document = ready(bclient, home)
    old = entry(event(agent, document, fake_clock))
    assert set(outcomes(upload(bclient, agent, [old])).values()) == {("ACCEPTED", None)}
    yesterday = local_today(fake_clock) - dt.timedelta(days=1)
    accepted(bclient, home)
    run(business_app, "privacy_deletions")

    late = entry(event(agent, document, fake_clock, ts=stamp(fake_clock.now())))
    replay = outcomes(upload(bclient, agent, [old, late]))
    assert replay[old["event_id"]] == ("DUPLICATE", None)
    assert replay[late["event_id"]] == ("DISCARDED", "DELETED_RANGE")
    backfill = [{"local_date": yesterday.isoformat(), "used_sec": 1200}]
    assert heartbeat(bclient, agent, fake_clock, used_sec=60, backfill=backfill).status_code == 200
    assert yesterday.isoformat() not in usage_dates(db, agent.device_id)
    today = local_today(fake_clock).isoformat()
    assert today in usage_dates(db, agent.device_id)  # kept while it is today

    fake_clock.set(next_local_midnight(fake_clock) + dt.timedelta(minutes=5))
    run(business_app, "privacy_deletions")
    assert today not in usage_dates(db, agent.device_id)
    refresh(bclient, agent)  # its access token expired overnight
    backfill = [{"local_date": today, "used_sec": 1800}]
    assert heartbeat(bclient, agent, fake_clock, backfill=backfill).status_code == 200
    assert today not in usage_dates(db, agent.device_id)


def test_us8_9_a_restore_from_before_a_deletion_never_serves_the_deleted_data(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:  # fmt: skip
    from ogk.modules.privacy.public import replay_journal  # noqa: PLC0415 - built by T194

    agent, document = ready(bclient, home)
    assert set(outcomes(upload(bclient, agent, [entry(event(agent, document, fake_clock))]))
               .values()) == {("ACCEPTED", None)}  # fmt: skip
    backup = sqlite3.connect(":memory:")
    db.backup(backup)  # the backup, taken before the deletion
    accepted(bclient, home)
    run(business_app, "privacy_deletions")
    backup.backup(db)  # restored: the deleted event is back in the file
    assert events_of(db, home.child_id) == 1

    replay_journal(business_app.state.container)
    assert events_of(db, home.child_id) == 0
    assert db.execute("SELECT count(*) FROM data_deletion_requests").fetchone()[0] == 1


# ----------------------------------------------------------------------------- E. a child
def test_us8_10_13_a_deleted_child_disappears_and_its_devices_end_revoked(  # noqa: PLR0917
    business_app: Any, bclient: TestClient, home: Household, neighbour: Household,
    fake_clock: FakeClock, db: sqlite3.Connection,
) -> None:  # fmt: skip
    confirming, _ = ready(bclient, home)
    silent, _ = ready(bclient, home)
    earlier = accepted(bclient, home)  # an activity deletion still pending
    name = db.execute("SELECT display_name_enc FROM children WHERE id = ?", (home.child_id,))
    assert name.fetchone()[0] is not None

    # Positive control on the same route: the owner deletes the child; others are refused.
    assert delete_child(bclient, neighbour, home.child_id).status_code == 404
    deleted = delete_child(bclient, home)
    assert deleted.status_code == 202, deleted.text
    assert delete_child(bclient, home).status_code == 404
    got = bclient.get(f"{API}/children/{home.child_id}", headers=home.session.headers())
    assert got.status_code == 404

    beat = heartbeat(bclient, confirming, fake_clock, used_sec=60)
    listed = instructions_of(beat)
    assert {i["scope"] for i in listed} == {"ACTIVITY", "CHILD"}
    # The earlier activity instruction stays confirmable; the CHILD one, confirmed last, revokes.
    for instruction in sorted(listed, key=lambda i: i["scope"] == "CHILD"):
        assert confirm(bclient, confirming, instruction["instruction_id"], fake_clock).status_code \
            == 200  # fmt: skip
    assert statuses(read_deletion(bclient, home, earlier["id"]).json())[confirming.device_id] == (
        "CONFIRMED"
    )
    status = db.execute("SELECT status FROM devices WHERE id = ?", (confirming.device_id,))
    assert status.fetchone()[0] == "REVOKED"

    fake_clock.advance(days=31)
    run(business_app, "privacy_deletions")
    run(business_app, "revoke_deleted_child_devices")
    status = db.execute("SELECT status FROM devices WHERE id = ?", (silent.device_id,))
    assert status.fetchone()[0] == "REVOKED"
    assert events_of(db, home.child_id) == 0
    assert usage_dates(db, confirming.device_id) == set()
    revoked = {r["target_id"]: r["actor_type"] for r in audit_entries(db, "DEVICE_REVOKED")}
    # The confirmation was the device's request (DEVICE); the 30-day job is SYSTEM (R-91, R-92).
    assert revoked == {confirming.device_id: "DEVICE", silent.device_id: "SYSTEM"}
    assert len(audit_entries(db, "CHILD_DELETED")) == 1
    row = db.execute(
        "SELECT age_band, time_zone FROM children WHERE id = ?", (home.child_id,)
    ).fetchone()
    assert tuple(row) == ("AGE_6_11", "UTC")


def test_us8_14_the_parent_follows_a_child_deletion_by_its_id(
    bclient: TestClient, home: Household
) -> None:
    ready(bclient, home)
    deleted = delete_child(bclient, home)
    assert deleted.status_code == 202, deleted.text
    body = deleted.json()
    followed = read_deletion(bclient, home, body["id"])
    assert followed.status_code == 200, followed.text
    assert followed.json()["child_id"] == home.child_id
    assert set(statuses(followed.json()).values()) <= {"PENDING", "DELIVERED"}


# ----------------------------------------------------------------------------- G. notice
@pytest.mark.red(story="US8", task="T196")
def test_us8_15_the_privacy_notice_lists_the_deletion_records() -> None:
    text = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
    for needle in (
        "data_deletion_requests",
        "device_deletion_instructions",
        "deletion_tombstones",
        "deletion_journal_state",
        "deletions.jsonl",
    ):
        assert needle in text


# ----------------------------------------------------------------------------- regressions
def test_a_deleted_childs_device_may_not_upload_events(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent, document = ready(bclient, home)
    db.execute("UPDATE devices SET status = 'DELETION_PENDING' WHERE id = ?", (agent.device_id,))
    refused = upload(bclient, agent, [entry(event(agent, document, fake_clock))])
    assert (refused.status_code, error_code(refused)) == (403, "DEVICE_DELETION_PENDING")
    assert events_of(db, home.child_id) == 0


def test_an_event_older_than_90_days_is_discarded(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    agent, document = ready(bclient, home)
    old = stamp(fake_clock.now() - dt.timedelta(days=91))
    sent = entry(event(agent, document, fake_clock, ts=old))
    assert outcomes(upload(bclient, agent, [sent]))[sent["event_id"]] == (
        "DISCARDED",
        "RETENTION_EXPIRED",
    )
