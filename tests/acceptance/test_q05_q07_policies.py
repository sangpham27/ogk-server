"""Quickstart M-S, Q5, Q5a - Q5c, Q6 and Q7 as user journeys (task T098; US3.1 - US3.23).

Every journey is green since group (h). They turned green per journey: US3.23 child view in
group (e) (T333), Q6 in the group (e) follow-ups (its audit count reads the table; the parent
policy-history route is T174, User Story 7), Q5a in group (f) (T314), the Q7 override journey in
the group (f) follow-ups (audit read from the table; the same revision fetched twice is asserted
as ignored), M-S and Q5c in group (g) (T116, T318), and the Q5 WebSocket journeys and the Q7
revoke race in group (h) (T122, T123; the revoke answers 200 with the Device body, as the
contract says). Q5b moved to test_q05b_backfill.py when T311 turned it green.
Endpoint details live in the contract, security and integration tests; these tests follow what a
parent, a child and an agent do. Timing (SC-015) is measured by T127 and T321 under tests/perf;
here the propagation paths are checked for order and content only, on the virtual clock.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import sqlite3
import uuid
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.agent_sim.client import PolicyRejected, PolicyVerifier
from tests.agent_sim.state import AgentState
from tests.api.devices.conftest import Household, enroll, new_code, remove, revoke

pytestmark = [
    pytest.mark.req(
        "FR-089",
        "FR-090",
        "FR-091",
        "FR-092",
        "FR-093",
        "FR-094",
        "FR-095",
        "FR-096",
        "FR-097",
        "FR-098",
        "FR-099",
        "FR-100",
        "FR-041",
        "FR-075",
    ),
]
# Red per journey: each turns green with T326, group (j), unless marked otherwise. The US3.23
# child-view journey is green since T333 (group e).

TZ = ZoneInfo("Europe/Berlin")  # the child's time zone (tests._support.accounts.create_child)
DAY = "000000000000" + "1" * 32 + "0000"  # default profile: 22:00 - 06:00 restricted (R-41)
CATEGORIES = (
    "EDUCATION",
    "ENTERTAINMENT",
    "SOCIAL_NETWORKING",
    "GAMING",
    "AGE_INAPPROPRIATE",
    "UNCLASSIFIED",
)
DEFAULT_CONTENT: dict[str, Any] = {
    "weekday_quota_min": 120,
    "weekend_quota_min": 180,
    "schedule_slots": DAY * 7,
    "safesearch_enabled": True,
    "categories": {c: "BLOCK" if c == "AGE_INAPPROPRIATE" else "ALLOW" for c in CATEGORIES},
    "applications": [],
    "domains": [],
}


# ----------------------------------------------------------------------------- helpers
@dataclass
class Agent:
    """A simulated agent: its credentials, its pinned key and the last valid policy it holds."""

    device_id: str
    access_token: str
    state: AgentState
    verifier: PolicyVerifier

    def headers(self, **extra: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}", **extra}


def enroll_agent(client: TestClient, household: Household, fingerprint: str) -> Agent:
    response = enroll(client, new_code(client, household), fingerprint=fingerprint)
    assert response.status_code == 201, response.text
    body = response.json()
    state = AgentState(
        device_id=body["device_id"],
        child_id=body["child_id"],
        fingerprint=fingerprint,
        access_token=body["access_token"],
        refresh_token=body["refresh_token"],
        signing_key_id=body["signing_key_id"],
        signing_public_key=body["policy_signing_public_key"],
    )
    verifier = PolicyVerifier({body["signing_key_id"]: body["policy_signing_public_key"]})
    return Agent(body["device_id"], body["access_token"], state, verifier)


def fingerprint() -> str:
    return uuid.uuid4().hex * 2


def content(**changes: Any) -> dict[str, Any]:
    return {**DEFAULT_CONTENT, **changes}


def child_policy(client: TestClient, household: Household) -> Any:
    return client.get(
        f"{API}/children/{household.child_id}/policy", headers=household.session.headers()
    )


def publish(client: TestClient, household: Household, expected: int, body: dict[str, Any]) -> Any:
    return client.post(
        f"{API}/children/{household.child_id}/policy/versions",
        json={"expected_version": expected, "content": body},
        headers=household.session.headers(),
    )


def publish_override(
    client: TestClient, household: Household, device_id: str, expected: int, body: dict[str, Any]
) -> Any:
    return client.post(
        f"{API}/devices/{device_id}/policy/versions",
        json={"expected_version": expected, "content": body},
        headers=household.session.headers(),
    )


def remove_override(client: TestClient, household: Household, device_id: str) -> Any:
    return client.delete(f"{API}/devices/{device_id}/policy", headers=household.session.headers())


def device_policy(client: TestClient, household: Household, device_id: str) -> Any:
    return client.get(f"{API}/devices/{device_id}/policy", headers=household.session.headers())


def fetch(client: TestClient, agent: Agent, etag: str | None = None) -> Any:
    extra = {} if etag is None else {"If-None-Match": etag}
    return client.get(f"{API}/device/policy", headers=agent.headers(**extra))


def apply(client: TestClient, agent: Agent) -> dict[str, Any]:
    """Fetch and verify; the agent's state keeps the last valid document."""
    response = fetch(client, agent)
    assert response.status_code == 200, response.text
    document = agent.verifier.verify(agent.state, response.json())
    assert document is not None
    return document


def local_today(clock: FakeClock) -> dt.date:
    return clock.now().astimezone(TZ).date()


def heartbeat(
    client: TestClient,
    agent: Agent,
    clock: FakeClock,
    *,
    used_sec: int = 0,
    backfill: list[dict[str, Any]] | None = None,
) -> Any:
    body: dict[str, Any] = {
        "applied_effective_revision": agent.state.applied_revision,
        "state": "ACTIVE",
        "agent_version": "1.0.0",
        "usage": {"local_date": local_today(clock).isoformat(), "used_sec": used_sec},
    }
    if backfill is not None:
        body["usage_backfill"] = backfill
    return client.post(f"{API}/device/heartbeats", json=body, headers=agent.headers())


def device_view(client: TestClient, household: Household, device_id: str) -> dict[str, Any]:
    response = client.get(f"{API}/devices/{device_id}", headers=household.session.headers())
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def no_address_client(app: Any) -> TestClient:
    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await app(scope, receive, send)

    return TestClient(no_peer, base_url="https://testserver", raise_server_exceptions=False)


def policy_rows(db: sqlite3.Connection) -> int:
    return int(db.execute("SELECT count(*) FROM policy_versions").fetchone()[0])


def policy_records(db: sqlite3.Connection, child_id: str) -> int:
    query = "SELECT count(*) FROM policy_audit_records WHERE child_id = ?"
    return int(db.execute(query, (child_id,)).fetchone()[0])


def audit_rows(db: sqlite3.Connection, child_id: str) -> list[dict[str, Any]]:
    """This child's policy audit records, oldest first, read from the table: the parent
    policy-history route is T174 (User Story 7)."""
    rows = db.execute(
        "SELECT action, actor_role, actor_user_id, device_id, source_ip_enc IS NOT NULL,"
        " previous_value, new_value FROM policy_audit_records WHERE child_id = ? ORDER BY seq",
        (child_id,),
    ).fetchall()
    return [
        {
            "action": action,
            "actor_role": role,
            "actor_user_id": None if user is None else str(uuid.UUID(str(user))),
            "device_id": None if device is None else str(uuid.UUID(str(device))),
            "has_source_ip": bool(has_ip),
            "previous_value": None if previous is None else json.loads(previous),
            "new_value": None if new is None else json.loads(new),
        }
        for action, role, user, device, has_ip, previous, new in rows
    ]


def error_code(response: Any) -> str:
    code: str = response.json()["error"]["code"]
    return code


# ----------------------------------------------------------------------------- M-S
@pytest.mark.req("FR-015", "FR-043", "FR-044")
def test_ms_integrated_skeleton(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    """Child with its default policy, enrollment, REST heartbeat with usage, signed fetch."""
    # US3.1: the default profile exists at once, as version 1, audited with the parent and IP.
    current = child_policy(bclient, home)
    assert current.status_code == 200, current.text
    assert (current.json()["version"], current.json()["content"]) == (1, DEFAULT_CONTENT)
    (created,) = audit_rows(db, home.child_id)
    assert (created["action"], created["actor_role"]) == ("POLICY_CREATED", "PARENT")
    assert created["actor_user_id"] == str(home.session.user_id)
    assert created["has_source_ip"]

    agent = enroll_agent(bclient, home, fingerprint())
    beat = heartbeat(bclient, agent, fake_clock, used_sec=600)
    assert beat.status_code == 200, beat.text
    assert beat.json()["sync_required"] is True
    document = apply(bclient, agent)
    assert document["source"]["version"] == 1
    assert document["screen_time"]["schedule_slots"] == DAY * 7
    view = device_view(bclient, home, agent.device_id)["connectivity"]
    assert view["used_today_sec"] == 600


# ----------------------------------------------------------------------------- Q5, Q5a
@pytest.mark.req("FR-015", "FR-023", "FR-025", "FR-039", "FR-043", "SC-015")
def test_q5_publish_reaches_the_device_over_websocket_and_heartbeat(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    pushed = enroll_agent(bclient, home, fingerprint())
    polling = enroll_agent(bclient, home, fingerprint())
    apply(bclient, pushed)
    apply(bclient, polling)

    with bclient.websocket_connect(f"{API}/device/ws", headers=pushed.headers()) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        # US3.3: a new version, returned with its version and the affected revisions.
        published = publish(bclient, home, 1, content(weekday_quota_min=90))
        assert published.status_code == 201, published.text
        result = published.json()
        assert result["policy"]["version"] == 2
        revisions = {d["device_id"]: d["effective_revision"] for d in result["affected_devices"]}
        # US3.13: only the new revision is pushed, after the commit.
        message = ws.receive_json()
        assert message["type"] == "policy.updated"
        assert message["payload"] == {"effective_revision": revisions[pushed.device_id]}
        document = apply(bclient, pushed)
        assert document["screen_time"]["weekday_quota_min"] == 90
        # US3.3: the document carries the contract's thresholds and grace period.
        assert document["screen_time"]["warning_thresholds_min"] == [10, 5, 1]
        assert document["screen_time"]["grace_period_sec"] == 60

    # US3.14: without a socket, the first heartbeat after publication asks for the fetch.
    beat = heartbeat(bclient, polling, fake_clock)
    assert beat.json()["sync_required"] is True
    assert beat.json()["latest_effective_revision"] == revisions[polling.device_id]
    assert apply(bclient, polling)["screen_time"]["weekday_quota_min"] == 90

    # US3.3: identical content is an ordinary publish (new version, 201).
    again = publish(bclient, home, 2, content(weekday_quota_min=90))
    assert (again.status_code, again.json()["policy"]["version"]) == (201, 3)


def test_q5_websocket_handshake_requires_a_header_token(
    bclient: TestClient, home: Household
) -> None:
    agent = enroll_agent(bclient, home, fingerprint())
    with bclient.websocket_connect(f"{API}/device/ws", headers=agent.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
    # US3.16: no token, or a token in the query string, is refused.
    for path, headers in (
        (f"{API}/device/ws", {}),
        (f"{API}/device/ws?access_token={agent.access_token}", {}),
    ):
        with (
            pytest.raises(Exception),  # noqa: B017, PT011 - refused at the handshake
            bclient.websocket_connect(path, headers=headers) as ws,
        ):
            ws.receive_json()


@pytest.mark.req("FR-040", "FR-044", "SC-016")
def test_q5a_signed_delivery_etag_and_tampering(bclient: TestClient, home: Household) -> None:
    agent = enroll_agent(bclient, home, fingerprint())
    first = fetch(bclient, agent)
    assert first.status_code == 200, first.text
    envelope = first.json()
    # US3.10: verifiable with the pinned key, with an ETag; unchanged → 304.
    assert agent.verifier.verify(agent.state, envelope) is not None
    etag = first.headers["ETag"]
    assert etag == f'"rev-{envelope["effective_revision"]}"'
    assert fetch(bclient, agent, etag).status_code == 304

    # US3.11 / SC-016: every one-byte change fails, and the last valid policy stays.
    kept = dict(agent.state.policy_cache or {})
    data = base64.b64decode(envelope["document"])
    for index in range(len(data)):
        changed = bytearray(data)
        changed[index] ^= 0x01
        forged = {**envelope, "document": base64.b64encode(bytes(changed)).decode()}
        with pytest.raises(PolicyRejected):
            agent.verifier.verify(agent.state, forged)
    assert agent.state.policy_cache == kept

    # US3.20: no offline mode in the document, and the exemptions are always there.
    document = agent.state.policy_cache or {}
    assert "offline_mode" not in document
    assert "offline_grace_days" not in document
    assert {e["value"] for e in document["exemptions"]} >= {"emergency.example"}

    # US3.12: a revoked device is refused (revoke answers 200 with the Device, per the contract).
    assert revoke(bclient, home, agent.device_id).status_code == 200
    refused = fetch(bclient, agent)
    assert (refused.status_code, error_code(refused)) == (403, "DEVICE_REVOKED")


# Q5b (the 0005 backfill) is green since T311: test_q05b_backfill.py.


# ----------------------------------------------------------------------------- Q5c
@pytest.mark.req("FR-027", "FR-043")
def test_q5c_usage_window_and_the_422_recovery(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    agent = enroll_agent(bclient, home, fingerprint())
    apply(bclient, agent)
    today = local_today(fake_clock)

    # US3.17 / US3.18: today and up to 7 earlier days, idempotent per (device, day).
    backfill = [
        {"local_date": (today - dt.timedelta(days=n)).isoformat(), "used_sec": 1800}
        for n in range(1, 8)
    ]
    for _ in range(2):
        beat = heartbeat(bclient, agent, fake_clock, used_sec=1200, backfill=backfill)
        assert beat.status_code == 200, beat.text
    view = device_view(bclient, home, agent.device_id)["connectivity"]
    assert view["used_today_sec"] == 1200
    assert view["remaining_today_sec"] is not None
    stored = db.execute(
        "SELECT count(*) FROM device_daily_usage WHERE device_id = ?", (agent.device_id,)
    ).fetchone()[0]
    assert stored == 8

    # US3.19: an entry dated today - 8 is dropped silently; the rest is stored.
    old = {"local_date": (today - dt.timedelta(days=8)).isoformat(), "used_sec": 60}
    dropped = heartbeat(bclient, agent, fake_clock, used_sec=1300, backfill=[old])
    assert dropped.status_code == 200, dropped.text
    assert device_view(bclient, home, agent.device_id)["connectivity"]["used_today_sec"] == 1300

    # US3.19: 86 401 s refuses the whole heartbeat; the agent drops the entry and retries.
    bad = {"local_date": (today - dt.timedelta(days=1)).isoformat(), "used_sec": 86_401}
    refused = heartbeat(bclient, agent, fake_clock, used_sec=1400, backfill=[bad])
    assert (refused.status_code, error_code(refused)) == (422, "VALIDATION_FAILED")
    fields = {d["field"] for d in refused.json()["error"]["details"]}
    assert fields == {"usage_backfill[0].used_sec"}
    assert device_view(bclient, home, agent.device_id)["connectivity"]["used_today_sec"] == 1300
    assert publish(bclient, home, 1, content(weekend_quota_min=60)).status_code == 201
    retried = heartbeat(bclient, agent, fake_clock, used_sec=1400, backfill=[])
    assert retried.status_code == 200, retried.text
    assert retried.json()["sync_required"] is True  # the publish made meanwhile still arrives


# ----------------------------------------------------------------------------- Q6
@pytest.mark.req("FR-024", "FR-026")
def test_q6_conflict_invalid_input_foreign_access_and_no_address(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    db: sqlite3.Connection,
) -> None:
    # US3.5: the second editor of version 1 gets VERSION_CONFLICT.
    assert publish(bclient, home, 1, content(weekday_quota_min=100)).status_code == 201
    late = publish(bclient, home, 1, content(weekday_quota_min=110))
    assert (late.status_code, error_code(late)) == (409, "VERSION_CONFLICT")
    assert late.json()["error"]["details"][0]["context"]["current_version"] == 2

    # US3.4: one detail per invalid field; nothing stored; the previous version still served.
    before = policy_rows(db)
    invalid = publish(
        bclient,
        home,
        2,
        content(schedule_slots=DAY * 7 + "1", weekday_quota_min=1441, unknown=True),
    )
    assert (invalid.status_code, error_code(invalid)) == (422, "VALIDATION_FAILED")
    fields = {d["field"] for d in invalid.json()["error"]["details"]}
    assert {"content.schedule_slots", "content.weekday_quota_min"} <= fields
    assert policy_rows(db) == before
    assert child_policy(bclient, home).json()["version"] == 2

    # US3.7: an exact exempt domain is refused; a covering wildcard is preserved.
    exact = content(
        domains=[
            {
                "action": "BLOCK",
                "domain": "emergency.example",
                "include_subdomains": False,
                "reason": "test",
            }
        ]
    )
    conflict = publish(bclient, home, 2, exact)
    assert (conflict.status_code, error_code(conflict)) == (422, "EXEMPTION_CONFLICT")
    db.execute(  # a synthetic exemption below a blockable parent domain
        "INSERT INTO exempted_resources (id, kind, value, include_subdomains, purpose, label)"
        " VALUES (?, 'DOMAIN', 'portal.school.example', 1, 'EDUCATION', 'School portal (test)')",
        (str(uuid.uuid4()),),
    )
    wildcard = content(
        domains=[
            {
                "action": "BLOCK",
                "domain": "school.example",
                "include_subdomains": True,
                "reason": "test",
            }
        ]
    )
    kept = publish(bclient, home, 2, wildcard)
    assert kept.status_code == 201, kept.text
    assert [w["code"] for w in kept.json()["warnings"]] == ["EXEMPTION_PRESERVED"]

    # US3.6: another household's child looks missing; nothing is audited for it.
    foreign = publish(bclient, neighbour, 1, content())
    theirs = bclient.post(
        f"{API}/children/{home.child_id}/policy/versions",
        json={"expected_version": 3, "content": content()},
        headers=neighbour.session.headers(),
    )
    assert foreign.status_code == 201
    assert theirs.status_code == 404
    # Counted in the table: the parent policy-history route is T174 (User Story 7).
    assert policy_records(db, home.child_id) == 3  # created, 2 and 3

    # US3.22: no resolvable client address → 503, nothing stored.
    before = policy_rows(db)
    with no_address_client(business_app) as blind:
        response = blind.post(
            f"{API}/children/{home.child_id}/policy/versions",
            json={"expected_version": 3, "content": content()},
            headers=home.session.headers(),
        )
    assert (response.status_code, error_code(response)) == (503, "CLIENT_ADDRESS_UNAVAILABLE")
    assert policy_rows(db) == before


# ----------------------------------------------------------------------------- Q7
@pytest.mark.req("FR-039", "FR-042", "SC-018")
def test_q7_override_anti_rollback_and_audit(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    first = enroll_agent(bclient, home, fingerprint())
    second = enroll_agent(bclient, home, fingerprint())
    apply(bclient, first)
    apply(bclient, second)
    seen = [first.state.applied_revision]

    # US3.8: the override reaches device A only.
    created = publish_override(bclient, home, first.device_id, 0, content(weekday_quota_min=30))
    assert created.status_code == 201, created.text
    for version in (1, 2):
        changed = publish_override(
            bclient, home, first.device_id, version, content(weekday_quota_min=30 + version)
        )
        assert changed.status_code == 201, changed.text
        seen.append(apply(bclient, first)["effective_revision"])
    # US3.9: the same revision fetched again is ignored; the applied policy stays.
    held = (first.state.applied_revision, dict(first.state.policy_cache or {}))
    again = fetch(bclient, first)
    assert again.status_code == 200, again.text
    assert again.json()["effective_revision"] == first.state.applied_revision
    assert first.verifier.verify(first.state, again.json()) is None
    assert (first.state.applied_revision, first.state.policy_cache) == held
    assert held[1]["screen_time"]["weekday_quota_min"] == 32
    view = device_policy(bclient, home, first.device_id).json()
    assert (view["has_override"], view["source"]["scope"]) == (True, "DEVICE")
    assert fetch(bclient, second, f'"rev-{second.state.applied_revision}"').status_code == 304

    # US3.8 / US3.9: removal falls back with a strictly higher revision; never lower.
    assert remove_override(bclient, home, first.device_id).status_code == 204
    fallback = apply(bclient, first)
    seen.append(fallback["effective_revision"])
    assert fallback["source"]["scope"] == "CHILD"
    assert seen == sorted(set(seen))

    # US3.21: every change audited with actor, IP, device, old and new values.
    entries = audit_rows(db, home.child_id)
    actions = [e["action"] for e in entries]
    assert actions.count("OVERRIDE_CREATED") == 1
    assert actions.count("OVERRIDE_REMOVED") == 1
    published = [e for e in entries if e["device_id"] == first.device_id]
    assert all(e["has_source_ip"] and e["actor_role"] == "PARENT" for e in published)
    assert any(e["previous_value"] and e["new_value"] for e in published)


@pytest.mark.req("SC-019")
def test_q7_revoke_wins_over_publish(bclient: TestClient, home: Household) -> None:
    """US3.15 / SC-019: after the revoke commits, no policy.updated; the socket closes 4403."""
    agent = enroll_agent(bclient, home, fingerprint())
    apply(bclient, agent)
    with bclient.websocket_connect(f"{API}/device/ws", headers=agent.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert revoke(bclient, home, agent.device_id).status_code == 200  # Device body (contract)
        published = publish(bclient, home, 1, content(weekday_quota_min=45))
        assert published.status_code == 201
        assert agent.device_id not in {d["device_id"] for d in published.json()["affected_devices"]}
        with pytest.raises(Exception) as closed:  # noqa: PT011 - the close frame ends the socket
            ws.receive_json()
    assert getattr(closed.value, "code", None) == 4403
    assert remove(bclient, home, agent.device_id).status_code == 204


# ----------------------------------------------------------------------------- US3.23
def test_child_view_reads_its_own_policy_and_history(
    bclient: TestClient, home: Household, neighbour: Household
) -> None:
    agent = enroll_agent(bclient, home, fingerprint())
    token = bclient.post(f"{API}/device/child-view-tokens", headers=agent.headers())
    assert token.status_code == 201, token.text
    child = {"Authorization": f"Bearer {token.json()['token']}"}

    policy = bclient.get(f"{API}/child-view/policy", headers=child)
    assert policy.status_code == 200, policy.text
    assert policy.json()["content"] == DEFAULT_CONTENT
    page = bclient.get(f"{API}/child-view/policy-history", headers=child)
    assert page.status_code == 200, page.text
    assert [e["source_ip"] for e in page.json()["items"]] == ["testclient"]  # as the parent
    neighbour_policy = child_policy(bclient, neighbour).json()["policy_id"]
    assert all(e["policy_id"] != neighbour_policy for e in page.json()["items"])

    # US3.6: a child view token cannot publish (the routes accept a parent session only).
    refused = bclient.post(
        f"{API}/children/{home.child_id}/policy/versions",
        json={"expected_version": 1, "content": content()},
        headers=child,
    )
    assert refused.status_code == 401
