"""US10 smoke test against a VPS deployment (docs/deployment/vps.md, "Updating to a new
release"; task T449; research R-104).

Run from the repository root; it drives the simulated agent in ``tests/agent_sim`` over HTTP and
the device WebSocket:

    PYTHONPATH=. python scripts/vps_smoke_us10.py --base https://<host> \
        --admin-email <admin-email> --evidence docs/evidence/vps-us10.txt

Synthetic data only: it creates one parent ``smoke-us10-<run>@example.test`` with one child. The
operator types the admin password at its prompt; the password is never echoed or stored.

1. The administrator provisions the test parent, who sets a password and creates the child.
   Agents 1 and 2 enroll for the child; agent 1 opens the WebSocket.
2. Agent 1 asks for more time with an ``Idempotency-Key`` (201); the same key returns the same
   request (200). The parent approves it: the grant is delivered over agent 1's socket and
   executed, and the request shows ``APPROVED`` with the grant ``EXECUTED``.
3. Agent 1 reports ``m.example.com``: stored as ``example.com``; the parent rejects it with a
   note, which the child view shows. A second approval of the first request is 409
   ``REQUEST_ALREADY_RESOLVED``. Agent 1 then reports a blocked application
   (``example-app.exe``); the parent rejects it, which makes no command, and the decision's
   household-audit detail never carries the executable (checked offline, SC-like US11's SC-042).
4. Agent 2 asks for more time; the parent revokes agent 2; the approval is 409
   ``TARGET_DEVICE_INACTIVE``, the request stays ``PENDING`` and is then rejected.
5. Agent 1's fourth pending request of a type is 409 ``TOO_MANY_PENDING_REQUESTS``.
6. Ten rounds of submit, approve (a website report: no command) and list give the p95 of the
   three routes (no limit in the spec; recorded as earlier smokes record theirs).
7. The parent revokes and removes every smoke device.

Not checkable without waiting: the 30-day expiry and the 90-day retention (their lease rows,
read-only, the next day). One kept-alive HTTP connection plus one WebSocket. It prints PASS/FAIL
lines with counts only, without tokens, passwords, codes, ids, notes, e-mail addresses or the
host (shown as ``<host>``), and appends them to ``--evidence`` when given. It ends with a
reminder of the checks only the project owner can run on the VPS.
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
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent, WsTransport
from tests.agent_sim.state import StateStore
from tests.perf.harness import percentile

from scripts.smoke_devices import SmokeDevices, cleans_up
from scripts.vps_smoke_us2 import CREATED, NO_CONTENT, OK, Abort, Account, Report, got
from scripts.vps_smoke_us3 import CONSENT_VERSION, TIME_ZONE, real_websocket

CONFLICT = 409
ROUNDS = 10  # heartbeats or reads before a step is declared failed
TIMED = 10  # calls per timed route
NOTE = "Not tonight"
REMINDER = (
    "  on the VPS (project owner, read-only): record MemoryCurrent / MemoryPeak (US8 peak about"
    " 168 MiB) and the database size; the expire_child_requests lease row exists (hourly);"
    " 0 ERROR lines in the journal since the update; count security events by reason"
)


class Report10(Report):
    def finish(self) -> int:
        self.say(
            f"us10 smoke: {f'{self.failures} FAILED' if self.failures else 'all checks passed'}"
        )
        if self.evidence is not None:
            with self.evidence.open("a", encoding="utf-8") as out:
                out.write("\n".join(self.lines) + "\n\n")
        return 1 if self.failures else 0


def child_call(
    agent: SimulatedAgent,
    method: str,
    body: dict[str, Any] | None = None,
    key: str | None = None,
) -> httpx.Response:
    """``/child-view/requests`` with a fresh child-view token, as the Tray UI calls it."""
    return agent.http.request(
        method,
        "/child-view/requests",
        token=agent.child_view_token(),
        json_body=body,
        headers={"Idempotency-Key": key} if key is not None else None,
    )


def decide(parent: Account, request_id: str, decision: str, note: str | None = None) -> Any:
    return parent.call(
        "POST",
        f"/child-requests/{request_id}/{decision}",
        json={} if note is None else {"note": note},
    )


def read_request(parent: Account, request_id: str) -> dict[str, Any]:
    response = parent.call("GET", f"/child-requests/{request_id}")
    body: dict[str, Any] = response.json() if response.status_code == OK else {}
    return body


def code_is(response: httpx.Response, status: int, code: str) -> bool:
    if response.status_code != status:
        return False
    return bool(response.json().get("error", {}).get("code") == code)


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
    audit_details: Callable[[], list[str]] | None = None,
) -> None:
    now = clock or (lambda: dt.datetime.now(dt.UTC))
    run_id = secrets.token_hex(4)
    started = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report.say(f"us10 smoke  run {run_id}  started {started}  base https://<host>")

    def need(label: str, ok: bool, detail: str = "") -> None:
        if not report.check(label, ok, detail):
            raise Abort(label)

    admin = Account(client)
    r = admin.login(admin_email, admin_password)
    need("the administrator signs in", r.status_code == OK, got(r))
    email = f"smoke-us10-{run_id}@example.test"
    r = admin.call("POST", "/admin/parents", json={"email": email, "display_name": "Smoke US10"})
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
    r = parent.call(
        "POST",
        "/children",
        json={"display_name": "Smoke Kid", "age_band": "AGE_6_11", "time_zone": TIME_ZONE},
    )
    need("parent creates the child (201)", r.status_code == CREATED, got(r))
    child = str(r.json()["id"])

    agents: list[SimulatedAgent] = []
    for index in range(2):
        r = parent.call(
            "POST",
            f"/children/{child}/enrollment-codes",
            json={"consent_acknowledged": True, "consent_text_version": CONSENT_VERSION},
        )
        need(f"a pairing code for agent {index + 1} (201)", r.status_code == CREATED, got(r))
        agent = SimulatedAgent(
            HttpTransport(client),
            StateStore(state_dir / f"agent-{index}.json"),
            Computer(f"fp-smoke-us10-{run_id}-{index}", name=f"Smoke PC {index + 1}"),
            ws=ws if index == 0 else None,
            today=lambda: now().astimezone(ZoneInfo(TIME_ZONE)).date(),
            clock=now,
        )
        fleet.track(agent.enroll(str(r.json()["code"])))
        agent.sync_policy()
        agents.append(agent)
    first, second = agents
    devices = [str(a.state.device_id) for a in agents]
    report.check("two agents enroll for one child", len(set(devices)) == 2)  # noqa: PLR2004

    with first.socket() as sock:
        need("agent 1 opens the WebSocket (hello)", bool(sock.hello))
        key = str(uuid.uuid4())
        r = child_call(first, "POST", {"type": "ADDITIONAL_TIME"}, key)
        need(
            "agent 1 asks for more time (201 PENDING)",
            r.status_code == CREATED and r.json().get("status") == "PENDING",
            got(r),
        )
        time_request = str(r.json()["id"])
        again = child_call(first, "POST", {"type": "ADDITIONAL_TIME"}, key)
        report.check(
            "the same Idempotency-Key returns the same request (200)",
            again.status_code == OK and again.json().get("id") == time_request,
            got(again),
        )
        r = decide(parent, time_request, "approve")
        grant = (r.json().get("grant_command") or {}) if r.status_code == OK else {}
        need(
            "the parent approves it (200 APPROVED with a grant)",
            r.status_code == OK and r.json().get("status") == "APPROVED" and bool(grant),
            got(r),
        )
        for _ in range(ROUNDS):
            sock.heartbeat()
            if grant.get("command_id") in first.executions:
                break
            settle()
        report.check(
            "the grant is delivered over the WebSocket and executed",
            first.executions.count(str(grant.get("command_id"))) == 1,
            f"{len(first.executions)} execution(s)",
        )
    shown: dict[str, Any] = {}
    for _ in range(ROUNDS):
        shown = read_request(parent, time_request)
        if (shown.get("grant_command") or {}).get("status") == "EXECUTED":
            break
        settle()
    report.check(
        "the request shows APPROVED with the grant EXECUTED",
        shown.get("status") == "APPROVED"
        and (shown.get("grant_command") or {}).get("status") == "EXECUTED",
    )

    r = child_call(first, "POST", {"type": "BLOCKED_SITE", "domain": "m.example.com"})
    report.check(
        "a website report from an m. host is stored as its registrable domain",
        r.status_code == CREATED and r.json().get("domain") == "example.com",
        got(r),
    )
    site_request = str(r.json().get("id", "")) if r.status_code == CREATED else ""
    r = decide(parent, site_request, "reject", NOTE)
    listed = child_call(first, "GET")
    notes = {
        item.get("id"): item.get("decision_note")
        for item in (listed.json().get("items", []) if listed.status_code == OK else [])
    }
    report.check(
        "the parent rejects it with a note the child view shows",
        r.status_code == OK and notes.get(site_request) == NOTE,
        got(r),
    )
    r = decide(parent, time_request, "approve")
    report.check(
        "a second approval is 409 REQUEST_ALREADY_RESOLVED",
        code_is(r, CONFLICT, "REQUEST_ALREADY_RESOLVED"),
        got(r),
    )

    # A blocked-application report (Contract Pack v1.10.0): the parent rejects it; rejection makes
    # no command, and the decision's household-audit detail carries {request_id, type, command_id}
    # and never the executable. The audit detail is not exposed over HTTP, so it is checked only
    # offline when a DB-backed reader is injected (as US11's SC-042 check is).
    before = audit_details() if audit_details is not None else []
    r = child_call(first, "POST", {"type": "BLOCKED_APP", "executable": "example-app.exe"})
    report.check(
        "a child reports a blocked application (201)",
        r.status_code == CREATED and r.json().get("executable") == "example-app.exe",
        got(r),
    )
    app_request = str(r.json().get("id", "")) if r.status_code == CREATED else ""
    r = decide(parent, app_request, "reject", NOTE)
    rejected_app = read_request(parent, app_request)
    report.check(
        "the parent rejects the application report and no command is created",
        r.status_code == OK
        and rejected_app.get("status") == "REJECTED"
        and rejected_app.get("grant_command") is None,
        got(r),
    )
    if audit_details is not None:
        fresh = audit_details()[len(before) :]
        clean = all("example-app.exe" not in d and "executable" not in d for d in fresh)
        report.check(
            "the household audit detail of the decision carries no executable",
            bool(fresh) and clean,
            f"{len(fresh)} new record(s)",
        )

    r = child_call(second, "POST", {"type": "ADDITIONAL_TIME"})
    need("agent 2 asks for more time (201)", r.status_code == CREATED, got(r))
    stranded = str(r.json()["id"])
    revoked = fleet.revoke(devices[1])
    need("the parent revokes agent 2 (200)", revoked.status_code == OK, got(revoked))
    r = decide(parent, stranded, "approve")
    report.check(
        "approval for the revoked agent 2 is 409 TARGET_DEVICE_INACTIVE",
        code_is(r, CONFLICT, "TARGET_DEVICE_INACTIVE"),
        got(r),
    )
    still = read_request(parent, stranded).get("status")
    rejected = decide(parent, stranded, "reject")
    report.check(
        "the request is still PENDING and can be rejected",
        still == "PENDING" and rejected.status_code == OK,
        got(rejected),
    )

    answers = [child_call(first, "POST", {"type": "ADDITIONAL_TIME"}) for _ in range(4)]
    report.check(
        "the fourth pending request of a type is 409 TOO_MANY_PENDING_REQUESTS",
        [a.status_code for a in answers[:3]] == [CREATED] * 3
        and code_is(answers[3], CONFLICT, "TOO_MANY_PENDING_REQUESTS"),
        f"{sum(a.status_code == CREATED for a in answers)} created",
    )
    for answer in answers[:3]:
        if answer.status_code == CREATED:
            decide(parent, str(answer.json()["id"]), "reject")

    times: dict[str, list[float]] = {"list": [], "submit": [], "approve": []}
    for index in range(TIMED):
        start = time.perf_counter()
        r = child_call(
            first, "POST", {"type": "BLOCKED_SITE", "domain": f"site{index}.example.com"}
        )
        times["submit"].append(time.perf_counter() - start)
        if r.status_code != CREATED:
            report.check("a timed submission is 201", False, got(r))
            break
        start = time.perf_counter()
        decided = decide(parent, str(r.json()["id"]), "approve")
        times["approve"].append(time.perf_counter() - start)
        start = time.perf_counter()
        listed = parent.call("GET", f"/children/{child}/requests")
        times["list"].append(time.perf_counter() - start)
        if decided.status_code != OK or listed.status_code != OK:
            report.check("a timed approval and list are 200", False, got(decided))
            break
    for route in ("list", "submit", "approve"):
        if times[route]:
            p95 = percentile(times[route], 95)
            report.say(f"  {route}: p95 {p95:.3f} s over {len(times[route])} calls")

    cleaned = fleet.revoke(devices[0]).status_code == OK
    for each in devices:
        cleaned = fleet.remove(each).status_code == NO_CONTENT and cleaned
    report.check("the parent revokes and removes every smoke device", cleaned)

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

    report = Report10(args.evidence)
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
        tempfile.TemporaryDirectory(prefix="ogk-us10-smoke-") as tmp,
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
