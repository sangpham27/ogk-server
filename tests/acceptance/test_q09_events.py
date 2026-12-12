"""Quickstart Q9 as user journeys (task T140; US5.1 - US5.12; Contract Pack v1.4.1,
``POST /device/event-batches``, agent-sync-protocol §7 and §10).

An enrolled agent uploads batches of activity events. Each journey is red until the GREEN task
named in its marker completes it: the route (T151, on top of the validator T149 and the
ingestion T150) or the retention job (T359). The no-content guarantee is checked here by
outcome and storage counts; the sentinel searches of logs, the database file and the crash path
are T143. Rate-limit and size details are in the contract tests (T141).
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid
from typing import Any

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
)
from tests.api.devices.conftest import Household, revoke

pytestmark = pytest.mark.req(
    "FR-048",
    "FR-049",
    "FR-050",
    "FR-051",
    "FR-052",
    "FR-053",
    "FR-053a",
    "FR-054",
    "FR-055",
    "FR-111",
    "FR-112",
    "FR-113",
    "FR-114",
)

EVENTS = f"{API}/device/event-batches"
SENTINEL = "zq-sentinel-7c1e"  # never stored, logged or echoed


# ----------------------------------------------------------------------------- helpers
def stamp(instant: dt.datetime) -> str:
    return instant.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def event(
    agent: Agent, document: dict[str, Any], clock: FakeClock, **changes: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "ts": stamp(clock.now()),
        "device_id": agent.device_id,
        "child_id": document["child_id"],
        "type": "app_start",
        "subject": "minecraft.exe",
        "duration_sec": 0,
        "policy_id": document["source"]["policy_id"],
    }
    body.update(changes)
    return body


def entry(body: dict[str, Any], event_id: str | None = None) -> dict[str, Any]:
    return {"event_id": event_id or str(uuid.uuid4()), "event": body}


def upload(client: TestClient, agent: Agent, entries: list[dict[str, Any]]) -> Any:
    batch = {"batch_id": str(uuid.uuid4()), "events": entries}
    return client.post(EVENTS, json=batch, headers=agent.headers())


def outcomes(response: Any) -> dict[str, tuple[str, str | None]]:
    assert response.status_code == 200, response.text
    return {r["event_id"]: (r["outcome"], r.get("reason")) for r in response.json()["results"]}


def stored(db: sqlite3.Connection, device_id: str) -> int:
    query = "SELECT count(*) FROM activity_events WHERE device_id = ?"
    return int(db.execute(query, (device_id,)).fetchone()[0])


def ready(client: TestClient, home: Household) -> tuple[Agent, dict[str, Any]]:
    agent = enroll_agent(client, home, fingerprint())
    return agent, apply(client, agent)


# ----------------------------------------------------------------------------- A. accepting
@pytest.mark.red(story="US5", task="T151")
@pytest.mark.req("SC-024")
def test_us5_1_2_a_valid_batch_is_stored_once_and_a_replay_is_duplicate(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent, document = ready(bclient, home)
    first = [
        entry(event(agent, document, fake_clock)),
        entry(event(agent, document, fake_clock, type="app_stop", duration_sec=600)),
        entry(event(agent, document, fake_clock, type="domain_query", subject="example.org")),
        entry(event(agent, document, fake_clock, type="unlock_request", subject="")),
    ]
    response = upload(bclient, agent, first)
    assert set(outcomes(response).values()) == {("ACCEPTED", None)}
    assert response.json()["summary"] == {
        "accepted": 4,
        "duplicate": 0,
        "discarded": 0,
        "rejected": 0,
    }
    assert stored(db, agent.device_id) == 4

    # Replayed, re-batched with a new event and with one body changed: stored events are
    # DUPLICATE whatever their content; only the new event is stored.
    changed = {**first[0], "event": {**first[0]["event"], "subject": "other.exe"}}
    twin = entry(event(agent, document, fake_clock))  # identical content, its own event_id
    again = outcomes(upload(bclient, agent, [changed, *first[1:], twin]))
    assert [again[e["event_id"]] for e in first] == [("DUPLICATE", None)] * 4
    assert again[twin["event_id"]] == ("ACCEPTED", None)
    assert stored(db, agent.device_id) == 5


@pytest.mark.red(story="US5", task="T151")
def test_us5_3_late_and_out_of_order_events_keep_their_time_within_the_bounds(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent, document = ready(bclient, home)
    now = fake_clock.now()
    late = entry(event(agent, document, fake_clock, ts=stamp(now - dt.timedelta(days=3))))
    earlier = entry(event(agent, document, fake_clock, ts=stamp(now - dt.timedelta(days=5))))
    skewed = entry(event(agent, document, fake_clock, ts=stamp(now + dt.timedelta(minutes=4))))
    future = entry(event(agent, document, fake_clock, ts=stamp(now + dt.timedelta(minutes=6))))
    expired = entry(event(agent, document, fake_clock, ts=stamp(now - dt.timedelta(days=91))))
    result = outcomes(upload(bclient, agent, [late, earlier, skewed, future, expired]))
    assert result[late["event_id"]] == ("ACCEPTED", None)
    assert result[earlier["event_id"]] == ("ACCEPTED", None)
    assert result[skewed["event_id"]] == ("ACCEPTED", None)
    assert result[future["event_id"]] == ("REJECTED", "TS_IN_FUTURE")
    assert result[expired["event_id"]] == ("DISCARDED", "RETENTION_EXPIRED")
    times = db.execute(
        "SELECT ts FROM activity_events WHERE device_id = ? ORDER BY ts", (agent.device_id,)
    ).fetchall()
    assert len(times) == 3  # the original times, never rewritten to the arrival time

    # A DISCARDED event is final: resent, it is DUPLICATE.
    assert outcomes(upload(bclient, agent, [expired]))[expired["event_id"]] == ("DUPLICATE", None)


# ----------------------------------------------------------------------------- B. rejecting
@pytest.mark.red(story="US5", task="T151")
@pytest.mark.req("SC-010", "SC-025")
def test_us5_4_5_7_8_a_mixed_batch_stores_the_valid_events_and_nothing_of_the_rest(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent, document = ready(bclient, home)
    valid = entry(event(agent, document, fake_clock))
    prohibited = entry({**event(agent, document, fake_clock), "window_title": SENTINEL})
    missing_body = event(agent, document, fake_clock)
    del missing_body["policy_id"]
    missing = entry(missing_body)
    url = entry(
        event(
            agent,
            document,
            fake_clock,
            type="domain_query",
            subject=f"https://www.example.org/{SENTINEL}",
        )
    )
    subdomain = entry(
        event(agent, document, fake_clock, type="blocked_domain", subject="www.example.org")
    )
    path = entry(event(agent, document, fake_clock, subject=f"C:\\Games\\{SENTINEL}.exe"))
    wrong_type = entry(event(agent, document, fake_clock, type="keystroke"))
    duration = entry(event(agent, document, fake_clock, duration_sec=30))  # app_start
    bad_ts = entry(event(agent, document, fake_clock, ts="2026-11-29 08:00:00"))
    batch = [valid, prohibited, missing, url, subdomain, path, wrong_type, duration, bad_ts]
    response = upload(bclient, agent, batch)
    result = outcomes(response)
    assert result == {
        valid["event_id"]: ("ACCEPTED", None),
        prohibited["event_id"]: ("REJECTED", "PROHIBITED_FIELD"),
        missing["event_id"]: ("REJECTED", "MISSING_FIELD"),
        url["event_id"]: ("REJECTED", "INVALID_SUBJECT"),
        subdomain["event_id"]: ("REJECTED", "INVALID_SUBJECT"),
        path["event_id"]: ("REJECTED", "INVALID_SUBJECT"),
        wrong_type["event_id"]: ("REJECTED", "INVALID_TYPE"),
        duration["event_id"]: ("REJECTED", "INVALID_DURATION"),
        bad_ts["event_id"]: ("REJECTED", "INVALID_TS"),
    }
    assert SENTINEL not in response.text
    assert stored(db, agent.device_id) == 1

    # Resubmitting stores nothing new: the valid event is DUPLICATE, the others are validated
    # again (REJECTED events are not recorded) and still refused.
    again = outcomes(upload(bclient, agent, batch))
    assert again[valid["event_id"]] == ("DUPLICATE", None)
    assert again[prohibited["event_id"]] == ("REJECTED", "PROHIBITED_FIELD")
    assert stored(db, agent.device_id) == 1


@pytest.mark.red(story="US5", task="T151")
def test_us5_6_events_for_another_device_child_or_policy_are_rejected(
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    agent, document = ready(bclient, home)
    other, other_document = ready(bclient, neighbour)
    device = entry(event(agent, document, fake_clock, device_id=other.device_id))
    child = entry(event(agent, document, fake_clock, child_id=other_document["child_id"]))
    policy = entry(
        event(agent, document, fake_clock, policy_id=other_document["source"]["policy_id"])
    )
    unknown = entry(event(agent, document, fake_clock, policy_id=str(uuid.uuid4())))
    result = outcomes(upload(bclient, agent, [device, child, policy, unknown]))
    assert result == {
        device["event_id"]: ("REJECTED", "DEVICE_MISMATCH"),
        child["event_id"]: ("REJECTED", "CHILD_MISMATCH"),
        policy["event_id"]: ("REJECTED", "UNKNOWN_POLICY"),
        unknown["event_id"]: ("REJECTED", "UNKNOWN_POLICY"),
    }
    assert stored(db, agent.device_id) == 0
    assert stored(db, other.device_id) == 0


# ----------------------------------------------------------------------------- C. limits
@pytest.mark.red(story="US5", task="T151")
def test_us5_9_oversized_and_malformed_batches_are_refused_whole(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent, document = ready(bclient, home)
    too_many = [entry(event(agent, document, fake_clock)) for _ in range(501)]
    refused = upload(bclient, agent, too_many)
    assert refused.status_code == 413
    assert error_code(refused) == "BATCH_TOO_LARGE"

    repeated = entry(event(agent, document, fake_clock))
    malformed = upload(bclient, agent, [repeated, repeated])
    assert malformed.status_code == 422
    assert error_code(malformed) == "MALFORMED_BATCH"

    unparseable = bclient.post(
        EVENTS,
        content=b'{"batch_id": "' + SENTINEL.encode() + b'", "events": [',
        headers={**agent.headers(), "Content-Type": "application/json"},
    )
    assert unparseable.status_code == 422
    assert error_code(unparseable) == "MALFORMED_BATCH"
    assert SENTINEL not in unparseable.text
    assert stored(db, agent.device_id) == 0

    # The full 500 is accepted.
    assert upload(bclient, agent, too_many[:500]).status_code == 200
    assert stored(db, agent.device_id) == 500


@pytest.mark.red(story="US5", task="T151")
def test_us5_10_a_device_over_its_rate_limit_gets_429_with_retry_after(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    agent, document = ready(bclient, home)
    for _ in range(30):
        assert (
            upload(bclient, agent, [entry(event(agent, document, fake_clock))]).status_code == 200
        )
        fake_clock.advance(seconds=10)
    limited = upload(bclient, agent, [entry(event(agent, document, fake_clock))])
    assert limited.status_code == 429
    assert error_code(limited) == "RATE_LIMITED"
    assert int(limited.headers["Retry-After"]) > 0
    fake_clock.advance(seconds=600)
    assert upload(bclient, agent, [entry(event(agent, document, fake_clock))]).status_code == 200


@pytest.mark.red(story="US5", task="T151")
def test_a_batch_after_the_revoke_is_refused_and_nothing_is_stored(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent, document = ready(bclient, home)
    assert upload(bclient, agent, [entry(event(agent, document, fake_clock))]).status_code == 200
    assert revoke(bclient, home, agent.device_id).status_code == 200
    refused = upload(bclient, agent, [entry(event(agent, document, fake_clock))])
    assert refused.status_code == 403
    assert error_code(refused) == "DEVICE_REVOKED"
    assert stored(db, agent.device_id) == 1


# ----------------------------------------------------------------------------- D. privacy
@pytest.mark.red(story="US5", task="T151")
def test_us5_11_the_subject_is_stored_encrypted(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent, document = ready(bclient, home)
    subject = "rarely-seen-game.exe"
    upload(bclient, agent, [entry(event(agent, document, fake_clock, subject=subject))])
    row = db.execute(
        "SELECT subject_enc, subject_index FROM activity_events WHERE device_id = ?",
        (agent.device_id,),
    ).fetchone()
    assert row is not None
    assert subject.encode() not in bytes(row[0])
    assert len(bytes(row[1])) == 32


@pytest.mark.red(story="US5", task="T359")
@pytest.mark.req("FR-078")
def test_us5_12_events_older_than_90_days_are_deleted_by_the_retention_job(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
) -> None:
    agent, document = ready(bclient, home)
    old = entry(
        event(agent, document, fake_clock, ts=stamp(fake_clock.now() - dt.timedelta(days=80)))
    )
    recent = entry(event(agent, document, fake_clock))
    assert upload(bclient, agent, [old, recent]).status_code == 200
    fake_clock.advance(days=11)  # the first event is now 91 days old
    assert business_app.state.container.jobs.run_once("retention_activity")
    assert stored(db, agent.device_id) == 1


# ----------------------------------------------------------------------------- isolation
@pytest.mark.red(story="US5", task="T151")
@pytest.mark.req("SC-026")
def test_us5_2_events_never_change_usage_quota_or_revisions(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent, document = ready(bclient, home)
    assert heartbeat(bclient, agent, fake_clock, used_sec=600).status_code == 200

    def usage() -> list[Any]:
        query = "SELECT * FROM device_daily_usage WHERE device_id = ? ORDER BY 1"
        return db.execute(query, (agent.device_id,)).fetchall()

    def revisions() -> list[Any]:
        query = "SELECT * FROM device_policy_state WHERE device_id = ?"
        return db.execute(query, (agent.device_id,)).fetchall()

    before = (usage(), revisions())
    stop = event(agent, document, fake_clock, type="app_stop", duration_sec=3600)
    assert upload(bclient, agent, [entry(stop) for _ in range(3)]).status_code == 200
    assert (usage(), revisions()) == before
    reply = heartbeat(bclient, agent, fake_clock, used_sec=600)
    assert reply.status_code == 200
    assert reply.json()["sync_required"] is False
