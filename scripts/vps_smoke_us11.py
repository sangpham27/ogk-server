"""US11 smoke test against a VPS deployment (docs/deployment/vps.md, "Updating to a new release";
tasks T458; research R-104).

Run from the repository root; it drives the simulated agent in ``tests/agent_sim`` over HTTP:

    PYTHONPATH=. python scripts/vps_smoke_us11.py --base https://<host> \
        --admin-email <admin-email> --evidence docs/evidence/vps-us11.txt

Synthetic data only: it creates one parent ``smoke-us11-<run>@example.test`` with one child and
one device, seeds a little activity, then reads every report. The operator types the admin
password at its prompt; the password is never echoed or stored.

1. The administrator provisions the test parent, who sets a password and creates the child; one
   agent enrolls (three sign-ins and one enrolment in total).
2. The agent reports a day's screen-time usage and a few events (an application, a domain, a
   blocked app), then hands the Tray UI a child-view token.
3. All four parent report routes and all four ``/child-view/reports/*`` routes answer 200, and
   the parent and child-view bodies are byte-for-byte identical (SC-041).
4. Ten timed reads of each report type give its p95.
5. The parent revokes and removes the smoke device.

It prints PASS/FAIL lines with counts and p95s only — never a token, password, code, id, e-mail
address, subject, domain or the host (shown as ``<host>``) — and appends them to ``--evidence``
when given. It ends with the checks only the project owner can run on the VPS (``MemoryCurrent`` /
``MemoryPeak``, the database size, and that reading wrote no household audit records, SC-042).
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import getpass
import json
import secrets
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.state import StateStore
from tests.perf.harness import percentile

from scripts.smoke_devices import SmokeDevices, cleans_up
from scripts.vps_smoke_us2 import CREATED, NO_CONTENT, OK, Abort, Account, Report, got
from scripts.vps_smoke_us3 import CONSENT_VERSION, TIME_ZONE

EVENTS = "/device/event-batches"
TIMED = 10  # timed reads per report type
RANGE_DAYS = 7
REPORTS = ("screen-time", "top-applications", "top-domains", "blocked-counts")
SEED_EVENTS = (
    ("app_start", "minecraft.exe", 0),
    ("app_stop", "minecraft.exe", 1800),  # top applications (running time + a launch)
    ("domain_query", "example.org", 0),  # top domains (registrable domain)
    ("blocked_app", "game.exe", 0),  # blocked counts (app)
    ("blocked_domain", "example.org", 0),  # blocked counts (domain)
)
REMINDER = (
    "  on the VPS (project owner, read-only): record MemoryCurrent / MemoryPeak and the database"
    " size; confirm 0 ERROR lines in the journal since the update; reading a report writes no"
    " household audit record and no security event (SC-042), checked offline by T457"
)


class Report11(Report):
    def finish(self) -> int:
        self.say(
            f"us11 smoke: {f'{self.failures} FAILED' if self.failures else 'all checks passed'}"
        )
        if self.evidence is not None:
            with self.evidence.open("a", encoding="utf-8") as out:
                out.write("\n".join(self.lines) + "\n\n")
        return 1 if self.failures else 0


def _query(report: str, first: dt.date, last: dt.date) -> str:
    base = f"from={first.isoformat()}&to={last.isoformat()}"
    return f"{base}&period=daily" if report == "screen-time" else base


def _seed_activity(agent: SimulatedAgent, now: Callable[[], dt.datetime]) -> None:
    policy_id = (agent.state.policy_cache or {}).get("source", {}).get("policy_id")
    entries = [
        {
            "event_id": str(uuid.uuid4()),
            "event": {
                "ts": now().astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "device_id": agent.state.device_id,
                "child_id": agent.state.child_id,
                "type": kind,
                "subject": subject,
                "duration_sec": duration,
                "policy_id": policy_id,
            },
        }
        for kind, subject, duration in SEED_EVENTS
    ]
    agent.device_request(
        "POST", EVENTS, json_body={"batch_id": str(uuid.uuid4()), "events": entries}
    )


@cleans_up
def run(  # noqa: PLR0915 - one linear scenario, kept in order for the evidence
    client: Any,
    admin_email: str,
    admin_password: str,
    report: Report,
    *,
    fleet: SmokeDevices,
    state_dir: Path,
    clock: Callable[[], dt.datetime] | None = None,
    audit_rows: Callable[[], int] | None = None,
) -> None:
    now = clock or (lambda: dt.datetime.now(dt.UTC))
    run_id = secrets.token_hex(4)
    started = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report.say(f"us11 smoke  run {run_id}  started {started}  base https://<host>")

    def need(label: str, ok: bool, detail: str = "") -> None:
        if not report.check(label, ok, detail):
            raise Abort(label)

    # 1. three sign-ins and one enrolment.
    admin = Account(client)
    need("the administrator signs in", admin.login(admin_email, admin_password).status_code == OK)
    email = f"smoke-us11-{run_id}@example.test"
    r = admin.call("POST", "/admin/parents", json={"email": email, "display_name": "Smoke US11"})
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

    r = parent.call(
        "POST",
        f"/children/{child}/enrollment-codes",
        json={"consent_acknowledged": True, "consent_text_version": CONSENT_VERSION},
    )
    need("a pairing code (201)", r.status_code == CREATED, got(r))
    agent = SimulatedAgent(
        HttpTransport(client),
        StateStore(state_dir / "agent.json"),
        Computer(f"fp-smoke-us11-{run_id}", name="Smoke PC"),
        today=lambda: now().astimezone(ZoneInfo(TIME_ZONE)).date(),
        clock=now,
    )
    device = fleet.track(agent.enroll(str(r.json()["code"])))
    agent.sync_policy()

    # 2. seed a day's usage and a few events, then a child-view token for the Tray UI.
    outcome = agent.heartbeat(used_sec=1800)
    need("the agent reports a heartbeat (usage)", outcome not in ("offline", "lost"), outcome)
    _seed_activity(agent, now)
    token = agent.child_view_token()
    report.check("the Tray UI obtains a child-view token", bool(token))

    today = now().astimezone(ZoneInfo(TIME_ZONE)).date()
    first = today - dt.timedelta(days=RANGE_DAYS - 1)
    audit_before = audit_rows() if audit_rows is not None else None

    # 3. every report answers 200, and the parent and child-view bodies are identical (SC-041).
    bodies: dict[str, dict[str, Any]] = {}
    for name in REPORTS:
        query = _query(name, first, today)
        pr = parent.call("GET", f"/children/{child}/reports/{name}?{query}")
        cr = agent.http.request("GET", f"/child-view/reports/{name}?{query}", token=token)
        ok = pr.status_code == OK and cr.status_code == OK
        need(f"report {name}: parent 200 and child-view 200", ok, f"{got(pr)} / {got(cr)}")
        identical = json.dumps(pr.json(), sort_keys=True) == json.dumps(cr.json(), sort_keys=True)
        report.check(f"report {name}: parent and child-view are byte-for-byte identical", identical)
        bodies[name] = pr.json()

    # The seeded events make the aggregates non-empty (so the reports are exercised, not just 200).
    report.check("top applications is non-empty", len(bodies["top-applications"]["items"]) >= 1)
    report.check("top domains is non-empty", len(bodies["top-domains"]["items"]) >= 1)
    blocked = bodies["blocked-counts"]["totals"]
    report.check(
        "blocked counts are non-zero",
        blocked["blocked_app_events"] >= 1 and blocked["blocked_domain_events"] >= 1,
    )

    cv = agent.http.request("GET", "/child-view/screen-time", token=agent.child_view_token())
    report.check("/child-view/screen-time answers 200", cv.status_code == OK, got(cv))

    # 4. ten timed reads of each report type.
    for name in REPORTS:
        query = _query(name, first, today)
        times = []
        for _ in range(TIMED):
            start = time.perf_counter()
            resp = parent.call("GET", f"/children/{child}/reports/{name}?{query}")
            times.append(time.perf_counter() - start)
            if resp.status_code != OK:
                break
        report.say(f"  {name}: p95 {percentile(times, 95):.3f} s over {len(times)} calls")

    # 5. reads write nothing (SC-042), checked here only when a DB-backed counter is injected.
    if audit_rows is not None and audit_before is not None:
        report.check(
            "reading the reports wrote no household audit record", audit_rows() == audit_before
        )

    # 6. the parent revokes and removes the smoke device in the normal path (so release() finds
    #    nothing left and never prints a "cleanup after the failure" line on a passing run).
    cleaned = fleet.revoke(device).status_code == OK
    cleaned = fleet.remove(device).status_code == NO_CONTENT and cleaned
    report.check("the parent revokes and removes every smoke device", cleaned)
    fleet.release(report)  # before returning; @cleans_up repeats it if a step raised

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

    report = Report11(args.evidence)
    password = getpass.getpass("Admin password (not echoed, not stored): ")
    transport = httpx.HTTPTransport(
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=1)
    )
    with (
        tempfile.TemporaryDirectory(prefix="ogk-us11-smoke-") as tmp,
        httpx.Client(base_url=f"https://{parts.netloc}", transport=transport, timeout=30) as client,
        contextlib.suppress(Abort),
    ):
        run(client, args.admin_email, password, report, state_dir=Path(tmp))
    return report.finish()


if __name__ == "__main__":
    raise SystemExit(main())
