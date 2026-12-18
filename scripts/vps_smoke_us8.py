"""US8 smoke test against a VPS deployment (docs/deployment/vps.md, "Updating to a new release";
task T423). Run it only **after** the rollback decision: it creates deletions, and from then on
the update can only roll forward.

Run from the repository root; it drives the simulated agent in ``tests/agent_sim`` over HTTP and
the device WebSocket:

    PYTHONPATH=. python scripts/vps_smoke_us8.py --base https://<host> \
        --admin-email <admin-email> --evidence docs/evidence/vps-us8.txt

Synthetic data only: it creates one parent ``smoke-us8-<run>@example.test`` with two children.
The operator types the admin password at its prompt; the password is never echoed or stored.

1. The administrator provisions the test parent, who sets a password and creates children A and
   B. Agents 1 and 2 enroll for child A, agent 3 for child B. Agent 1 opens the WebSocket; agents
   1 and 2 upload events and report usage.
2. The parent requests the deletion of child A's activity data with an ``Idempotency-Key``
   (202); the same key returns the same request (200). Agent 1 confirms over the WebSocket,
   agent 2 in its next REST heartbeat; the request ends ``COMPLETED`` with both ``CONFIRMED``.
3. Agent 1's old events sent again are ``DUPLICATE``; a new event in the deleted range is
   ``DISCARDED DELETED_RANGE``.
4. The parent deletes child B (202): the child is 404, agent 3's policy fetch is 403
   ``DEVICE_DELETION_PENDING``; agent 3 confirms the ``CHILD`` instruction, is then refused
   ``DEVICE_REVOKED`` and wipes its state.
5. The parent revokes and removes child A's devices.

One kept-alive HTTP connection plus one WebSocket. It prints PASS/FAIL lines with counts only,
without tokens, passwords, codes, ids, e-mail addresses or the host (shown as ``<host>``), and
appends them to ``--evidence`` when given. It ends with a reminder of the checks only the project
owner can run on the VPS.
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import secrets
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from tests.agent_sim.client import (
    AgentRevoked,
    Computer,
    HttpTransport,
    SimulatedAgent,
    WsTransport,
)
from tests.agent_sim.events import EventSchedule
from tests.agent_sim.state import StateStore

from scripts.smoke_devices import SmokeDevices, cleans_up
from scripts.vps_smoke_us2 import API, CREATED, NO_CONTENT, OK, Abort, Account, Report, got
from scripts.vps_smoke_us3 import CONSENT_VERSION, TIME_ZONE, real_websocket

ACCEPTED_202 = 202
FORBIDDEN = 403
NOT_FOUND = 404
ROUNDS = 10  # heartbeats or reads before a step is declared failed
REMINDER = (
    "  on the VPS (project owner, read-only): the journal /var/lib/ogk/journal/deletions.jsonl"
    " grew by 2 lines and keeps mode 600 owner ogk; `sudo systemctl restart ogk`, then readiness"
    " and `ogk privacy journal-status` (entries to replay: 0); the next day, count the"
    " tombstones with end_day_cleared_at set (a number only); count security events by reason"
    " (DEVICE_REVOKED with CHILD_DELETED: +1 per run); record MemoryCurrent / MemoryPeak and"
    " the database size"
)


class Report8(Report):
    def finish(self) -> int:
        self.say(
            f"us8 smoke: {f'{self.failures} FAILED' if self.failures else 'all checks passed'}"
        )
        if self.evidence is not None:
            with self.evidence.open("a", encoding="utf-8") as out:
                out.write("\n".join(self.lines) + "\n\n")
        return 1 if self.failures else 0


def replay(agent: SimulatedAgent, entries: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
    """Send ``entries`` as one event batch with the agent's token; the outcomes in order."""
    body = {"batch_id": str(uuid.uuid4()), "events": entries}
    response = agent.device_request("POST", "/device/event-batches", json_body=body)
    if response.status_code != OK:
        return [("HTTP", str(response.status_code))]
    return [(str(r["outcome"]), r.get("reason")) for r in response.json()["results"]]


def as_entries(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"event_id": e["event_id"], "event": {k: v for k, v in e.items() if k != "event_id"}}
        for e in events
    ]


def keyed(parent: Account, method: str, path: str, key: str) -> httpx.Response:
    """A parent call with an ``Idempotency-Key`` (``Account.call`` sends no extra header)."""
    headers = {
        "Cookie": f"ogk_session={parent.token}",
        "X-CSRF-Token": parent.csrf,
        "Idempotency-Key": key,
    }
    return parent.client.request(method, f"{API}{path}", json={}, headers=headers)


@cleans_up
def run(  # noqa: PLR0912, PLR0915 - one linear scenario, kept in order for the evidence
    client: Any,
    ws: WsTransport,
    admin_email: str,
    admin_password: str,
    report: Report,
    *,
    fleet: SmokeDevices,
    state_dir: Path,
    clock: Callable[[], dt.datetime] | None = None,
    settle: Callable[[], object] = lambda: time.sleep(2),
    connections: Callable[[], int | None] = lambda: None,
) -> None:
    now = clock or (lambda: dt.datetime.now(dt.UTC))
    run_id = secrets.token_hex(4)
    started = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report.say(f"us8 smoke  run {run_id}  started {started}  base https://<host>")

    def need(label: str, ok: bool, detail: str = "") -> None:
        if not report.check(label, ok, detail):
            raise Abort(label)

    admin = Account(client)
    r = admin.login(admin_email, admin_password)
    need("the administrator signs in", r.status_code == OK, got(r))
    r = admin.call("GET", "/auth/session")
    need("GET /auth/session is 200", r.status_code == OK, got(r))
    admin.csrf = str(r.json()["csrf_token"])
    email = f"smoke-us8-{run_id}@example.test"
    r = admin.call("POST", "/admin/parents", json={"email": email, "display_name": "Smoke US8"})
    need("admin provisions a synthetic parent (201)", r.status_code == CREATED, got(r))
    temporary = str(r.json()["temporary_password"])
    parent = Account(client)
    need("parent signs in", parent.login(email, temporary).status_code == OK)
    password = "Smoke-" + secrets.token_urlsafe(18)
    r = parent.call(
        "POST", "/auth/password", json={"current_password": temporary, "new_password": password}
    )
    need("parent changes the password (204)", r.status_code == NO_CONTENT, got(r))
    parent = Account(client)
    need("parent signs in with the new password", parent.login(email, password).status_code == OK)
    fleet.parent = parent

    children: list[str] = []
    for index, name in enumerate(("Smoke Kid A", "Smoke Kid B")):
        r = parent.call(
            "POST",
            "/children",
            json={"display_name": name, "age_band": "AGE_6_11", "time_zone": TIME_ZONE},
        )
        need(f"parent creates child {'AB'[index]} (201)", r.status_code == CREATED, got(r))
        children.append(str(r.json()["id"]))
    child_a, child_b = children

    agents: list[SimulatedAgent] = []
    for index, child in enumerate((child_a, child_a, child_b)):
        r = parent.call(
            "POST",
            f"/children/{child}/enrollment-codes",
            json={"consent_acknowledged": True, "consent_text_version": CONSENT_VERSION},
        )
        need(f"a pairing code for agent {index + 1} (201)", r.status_code == CREATED, got(r))
        agent = SimulatedAgent(
            HttpTransport(client),
            StateStore(state_dir / f"agent-{index}.json"),
            Computer(f"fp-smoke-us8-{run_id}-{index}", name=f"Smoke PC {index + 1}"),
            ws=ws if index == 0 else None,
            today=lambda: now().astimezone(ZoneInfo(TIME_ZONE)).date(),
            clock=now,
            events=EventSchedule(now),
        )
        fleet.track(agent.enroll(str(r.json()["code"])))
        agent.sync_policy()
        agents.append(agent)
    online, offline, kid_b = agents
    devices = [str(a.state.device_id) for a in agents]
    report.check(
        "three agents enroll: two for child A, one for child B",
        len(set(devices)) == 3 and all(a.state.policy_cache for a in agents),  # noqa: PLR2004
    )

    with online.socket() as sock:
        need("agent 1 opens the WebSocket (hello)", bool(sock.hello))
        sent: list[dict[str, Any]] = []
        for agent in (online, offline):
            for subject in ("game.exe", "example.org"):
                kind = "app_start" if subject.endswith(".exe") else "domain_query"
                agent.record_event(kind, subject)
            if agent is online:
                sent = [dict(e) for e in agent.state.event_queue]
            agent.upload_events(reconnected=True)
        uploaded = online.last_outcomes + offline.last_outcomes
        need(
            "both agents of child A upload their events (all ACCEPTED)",
            len(uploaded) == 4 and set(uploaded) == {"ACCEPTED"},  # noqa: PLR2004
            f"{len(uploaded)} outcome(s)",
        )
        sock.heartbeat(used_sec=600)
        offline.heartbeat(used_sec=300)

        key = str(uuid.uuid4())
        first = keyed(parent, "POST", f"/children/{child_a}/activity-deletions", key)
        need(
            "the parent requests the activity deletion (202)",
            first.status_code == ACCEPTED_202,
            got(first),
        )
        deletion_id = str(first.json()["id"])
        again = keyed(parent, "POST", f"/children/{child_a}/activity-deletions", key)
        report.check(
            "the same Idempotency-Key returns the same request (200)",
            again.status_code == OK and again.json().get("id") == deletion_id,
            got(again),
        )
        for _ in range(ROUNDS):
            sock.heartbeat()
            if online.state.deleted_instruction_ids:
                break
            settle()
        report.check(
            "agent 1 confirms over the WebSocket", len(online.state.deleted_instruction_ids) == 1
        )
    offline.heartbeat()
    report.check(
        "agent 2 confirms in its next REST heartbeat",
        len(offline.state.deleted_instruction_ids) == 1,
    )

    body: dict[str, Any] = {}
    for _ in range(ROUNDS):
        r = parent.call("GET", f"/activity-deletions/{deletion_id}")
        body = r.json() if r.status_code == OK else {}
        if body.get("server_status") == "COMPLETED":
            break
        settle()
    statuses = [d.get("status") for d in body.get("devices", [])]
    report.check(
        "the request is COMPLETED and both instructions CONFIRMED",
        body.get("server_status") == "COMPLETED" and statuses == ["CONFIRMED", "CONFIRMED"],
        f"{body.get('server_status')}, {len(statuses)} instruction(s)",
    )

    old = replay(online, as_entries(sent))
    report.check(
        "the old events sent again are DUPLICATE",
        bool(old) and {o for o, _ in old} == {"DUPLICATE"},
        f"{len(old)} outcome(s)",
    )
    fresh = [{**sent[0], "event_id": str(uuid.uuid4())}] if sent else []
    late = replay(online, as_entries(fresh))
    report.check(
        "a new event in the deleted range is DISCARDED DELETED_RANGE",
        late == [("DISCARDED", "DELETED_RANGE")],
    )

    r = parent.call("DELETE", f"/children/{child_b}")
    need("the parent deletes child B (202)", r.status_code == ACCEPTED_202, got(r))
    fleet.forget(devices[2])  # the server ends it with the child (CHILD_DELETED)
    r = parent.call("GET", f"/children/{child_b}")
    report.check("child B is 404", r.status_code == NOT_FOUND, got(r))
    r = kid_b.device_request("GET", "/device/policy")
    pending = r.status_code == FORBIDDEN and r.json()["error"]["code"] == "DEVICE_DELETION_PENDING"
    report.check("agent 3's policy fetch is 403 DEVICE_DELETION_PENDING", pending, got(r))
    kid_b.heartbeat()
    report.check(
        "agent 3 confirms the CHILD instruction",
        len(kid_b.state.deleted_instruction_ids) == 1 and not kid_b.state.enforcing,
    )
    try:
        kid_b.heartbeat()
        refused = False
    except AgentRevoked:
        refused = True
    report.check(
        "agent 3 is then refused DEVICE_REVOKED and wipes its state",
        refused and kid_b.state.device_id is None,
    )

    cleaned = True
    for each in devices[:2]:
        cleaned = fleet.revoke(each).status_code == OK and cleaned
        cleaned = fleet.remove(each).status_code == NO_CONTENT and cleaned
    report.check("the parent revokes and removes child A's devices", cleaned)

    fleet.release(report)  # before signing out; cleans_up repeats it if a step raised
    for account in (parent, admin):
        account.call("POST", "/auth/logout")
    count = connections()
    if count is not None:
        report.check(
            "every HTTP request went over one connection", count == 1, f"{count} connection(s)"
        )
    report.say(REMINDER)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--base", required=True, help="https://<host>")
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--evidence", type=Path, help="append the report to this file")
    args = parser.parse_args(argv)
    parts = urlsplit(args.base)
    if parts.scheme != "https" or not parts.hostname:
        parser.error("--base must be an https:// URL")

    report = Report8(args.evidence)
    password = getpass.getpass("Admin password (not echoed, not stored): ")
    streams: list[object] = []  # kept, so a closed stream's id can't be reused

    def track(response: httpx.Response) -> None:
        stream = response.extensions.get("network_stream")
        if stream is not None and all(stream is not s for s in streams):
            streams.append(stream)

    transport = httpx.HTTPTransport(
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=1)
    )
    with (
        tempfile.TemporaryDirectory(prefix="ogk-us8-smoke-") as tmp,
        httpx.Client(
            base_url=f"https://{parts.netloc}",
            transport=transport,
            timeout=30,
            event_hooks={"response": [track]},
        ) as client,
    ):
        try:
            run(
                client,
                real_websocket(parts.netloc),
                args.admin_email,
                password,
                report,
                state_dir=Path(tmp),
                connections=lambda: len(streams),
            )
        except Abort as exc:
            report.say(f"  stopped after a failed step: {exc}")
        except Exception as exc:  # noqa: BLE001 - report the type only, never a body
            report.check("no unexpected error", False, type(exc).__name__)
        finally:
            del password
    report.say(f"  agent state folder deleted: {not Path(tmp).exists()}")
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
