"""US6 smoke test against a VPS deployment (docs/deployment/vps.md, step 11; task T387).

Run from the repository root; it drives the simulated agent in ``tests/agent_sim``:

    PYTHONPATH=. python scripts/vps_smoke_us6.py --base https://<host> \
        --admin-email <admin-email> --evidence docs/evidence/vps-us6.txt

Synthetic data only: one parent ``smoke-us6-<run>@example.test`` with one child and three
computers. The operator types the admin password at its prompt; it is never echoed or stored.

1. The administrator provisions the parent, who sets a password and creates a child; three
   simulated agents enroll, one per command type, and open the device WebSocket.
2. SC-004 (research R-79): 20 rounds; in each, one command per type, each to its own agent
   (issue → ``command.deliver`` → ``command.ack`` → ``command.result`` → the parent reads
   ``EXECUTED``), timed from the issue request to that read. A round every 6.5 s keeps every
   device under 10 commands per minute, so this takes about two minutes. It prints the p95 per
   type against 5 s. The sockets then close.
3. A LOCK on the second computer, never delivered, waits for its expiry (10 minutes) while the
   rest runs: a result sent after it is answered ``EXPIRED``, unchanged.
4. On the first computer, offline: a repeated ``Idempotency-Key`` returns the same command; a
   LOCK and then an UNLOCK supersede the LOCK, and the next REST heartbeat executes the UNLOCK
   (and the waiting grant), never the LOCK.
5. On the third computer, offline: 10 commands within a minute are accepted and the 11th is 429
   with ``Retry-After``; revoking the computer closes its open commands (``EXPIRED``) and a new
   command is 409.
6. Every computer is revoked and removed. A closing reminder: record ``MemoryCurrent``,
   ``MemoryPeak`` and the database size now.

The whole run takes about 12 minutes (step 3's expiry). One kept-alive HTTP connection plus the
three WebSockets: the client keeps an idle connection for 30 s, longer than a round's 6.5 s, so
the run fails if it reconnected except right after its two long waits (61 s and the expiry),
after which a new connection is expected and allowed. It prints PASS/FAIL
lines without tokens, passwords, codes, ids, e-mail addresses or the host (shown as
``<host>``), and appends them to ``--evidence`` when given. The agents' state files are kept in
a temporary folder that is deleted at the end.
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
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from tests.agent_sim.client import AgentSocket, Computer, HttpTransport, SimulatedAgent, WsTransport
from tests.agent_sim.state import StateStore
from tests.perf.harness import percentile

from scripts.smoke_devices import SmokeDevices, cleans_up
from scripts.vps_smoke_us2 import API, CREATED, NO_CONTENT, OK, Abort, Account, Report, got
from scripts.vps_smoke_us3 import real_websocket

CONSENT_VERSION = "v1"
TIME_ZONE = "Europe/Berlin"
KINDS = ("LOCK", "UNLOCK", "GRANT_EXTRA_TIME")
ROUNDS = 20
ROUND_SEC = 6.5  # 60 / 6.5 < 10 commands per device per minute
WINDOW_SEC = 61.0  # one rate-limit window and a second
EXPIRY = dt.timedelta(minutes=10, seconds=5)  # a LOCK's 10 minutes and a margin
LIMIT_SEC = 5.0  # SC-004: p95 per type
PER_MINUTE = 10
KEEPALIVE_SEC = 30.0  # the client keeps its idle connection across a round's 6.5 s
PUMPS = 20
CONFLICT = 409
TOO_MANY = 429
OPEN = ("PENDING", "DELIVERED", "ACKNOWLEDGED")


def client_limits() -> httpx.Limits:
    """One connection, kept while idle for ``KEEPALIVE_SEC`` (httpx's default is 5 s)."""
    return httpx.Limits(
        max_connections=1, max_keepalive_connections=1, keepalive_expiry=KEEPALIVE_SEC
    )


class ConnectionCounter:
    """Counts the HTTP connections used. Each stream is kept, so a closed stream's ``id``
    can't be reused by a later one and hide a reconnect."""

    def __init__(self) -> None:
        self._streams: dict[int, object] = {}

    def track(self, response: Any) -> None:
        stream = response.extensions.get("network_stream")
        if stream is not None:
            self._streams[id(stream)] = stream

    def count(self) -> int:
        return len(self._streams)


class Report6(Report):
    def finish(self) -> int:
        self.say(
            f"us6 smoke: {f'{self.failures} FAILED' if self.failures else 'all checks passed'}"
        )
        if self.evidence is not None:
            with self.evidence.open("a", encoding="utf-8") as out:
                out.write("\n".join(self.lines) + "\n\n")
        return 1 if self.failures else 0


def issue(parent: Account, device_id: str, kind: str, *, key: str | None = None) -> httpx.Response:
    headers = {"Cookie": f"ogk_session={parent.token}", "X-CSRF-Token": parent.csrf}
    if key is not None:
        headers["Idempotency-Key"] = key
    response: httpx.Response = parent.client.post(
        f"{API}/devices/{device_id}/commands", json={"type": kind}, headers=headers
    )
    return response


def command_status(parent: Account, command_id: str) -> str:
    response = parent.call("GET", f"/commands/{command_id}")
    return str(response.json().get("status")) if response.status_code == OK else got(response)


def complete(sock: AgentSocket, agent: SimulatedAgent, command_id: str) -> bool:
    """Handle server messages until the agent has completed ``command_id``."""
    for _ in range(PUMPS):
        if command_id in agent.state.command_results:
            return True
        sock.pump()
    return command_id in agent.state.command_results


@cleans_up
def run(  # noqa: PLR0915 - one linear scenario, kept in order for the evidence
    client: Any,
    ws: WsTransport,
    admin_email: str,
    admin_password: str,
    report: Report,
    *,
    fleet: SmokeDevices,
    state_dir: Path,
    clock: Callable[[], dt.datetime] | None = None,
    wait: Callable[[float], None] = time.sleep,
    connections: Callable[[], int | None] = lambda: None,
) -> None:
    now = clock or (lambda: dt.datetime.now(dt.UTC))
    idle_waits = 0

    def pause(seconds: float) -> None:
        # After a wait this long, either side may close the idle connection (the client after
        # KEEPALIVE_SEC, nginx after its keepalive_timeout): the next request may reconnect.
        nonlocal idle_waits
        if seconds >= KEEPALIVE_SEC:
            idle_waits += 1
        wait(seconds)

    run_id = secrets.token_hex(4)
    started = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report.say(f"us6 smoke  run {run_id}  started {started}  base https://<host>")

    def need(label: str, ok: bool, detail: str = "") -> None:
        if not report.check(label, ok, detail):
            raise Abort(label)

    # ------------------------------------------------------------------ 1. accounts and agents
    admin = Account(client)
    r = admin.login(admin_email, admin_password)
    need("the administrator signs in", r.status_code == OK, got(r))
    email = f"smoke-us6-{run_id}@example.test"
    r = admin.call("POST", "/admin/parents", json={"email": email, "display_name": "Smoke US6"})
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
    need("parent creates a child (201)", r.status_code == CREATED, got(r))
    child_id = str(r.json()["id"])

    agents: dict[str, SimulatedAgent] = {}
    devices: dict[str, str] = {}
    for number, kind in enumerate(KINDS, start=1):
        r = parent.call(
            "POST",
            f"/children/{child_id}/enrollment-codes",
            json={"consent_acknowledged": True, "consent_text_version": CONSENT_VERSION},
        )
        need(f"a pairing code for computer {number} (201)", r.status_code == CREATED, got(r))
        agent = SimulatedAgent(
            HttpTransport(client),
            StateStore(state_dir / f"agent-{number}.json"),
            Computer(f"fp-smoke-us6-{run_id}-{number}", name=f"Smoke PC {number}"),
            ws=ws,
            today=lambda: now().astimezone(ZoneInfo(TIME_ZONE)).date(),
            clock=now,
        )
        devices[kind] = fleet.track(agent.enroll(str(r.json()["code"])))
        agents[kind] = agent
    need("three agents enroll, one per command type", len(set(devices.values())) == len(KINDS))

    # ------------------------------------------------------------------ 2. SC-004
    times: dict[str, list[float]] = {kind: [] for kind in KINDS}
    issued: dict[str, list[str]] = {kind: [] for kind in KINDS}
    executed = True
    with ExitStack() as stack:
        sockets = {kind: stack.enter_context(agents[kind].socket()) for kind in KINDS}
        need("the three WebSockets open (hello)", all(s.hello for s in sockets.values()))
        for round_number in range(ROUNDS):
            for kind in KINDS:
                start = time.perf_counter()
                r = issue(parent, devices[kind], kind)
                if r.status_code != CREATED:  # reported only when it fails
                    need(f"{kind} round {round_number + 1} is issued (201)", False, got(r))
                command_id = str(r.json()["id"])
                issued[kind].append(command_id)
                done = complete(sockets[kind], agents[kind], command_id)
                status = command_status(parent, command_id)
                times[kind].append(time.perf_counter() - start)
                executed = executed and done and status == "EXECUTED"
            if round_number < ROUNDS - 1:
                pause(ROUND_SEC)
    once = all(agents[kind].executions == issued[kind] for kind in KINDS)  # in order, each once
    report.check(
        f"all {ROUNDS * len(KINDS)} commands are EXECUTED, each executed once by its agent",
        executed and once,
    )
    for kind in KINDS:
        p95 = percentile(times[kind], 95)
        report.check(
            f"{kind}: p95 {p95:.3f} s over {len(times[kind])} trials (limit 5 s)",
            len(times[kind]) == ROUNDS and p95 <= LIMIT_SEC,
            f"max {max(times[kind]):.3f} s",
        )

    # ------------------------------------------------------------------ 3. the late result
    late_device = devices["UNLOCK"]
    pause(WINDOW_SEC)  # every device starts a new rate-limit window
    r = issue(parent, late_device, "LOCK")
    need("a LOCK for the expiry check is issued (201)", r.status_code == CREATED, got(r))
    late_id = str(r.json()["id"])
    due = now() + EXPIRY

    # ------------------------------------------------------------------ 4. offline: first computer
    first = devices["LOCK"]
    key = str(uuid.uuid4())
    one, two = (
        issue(parent, first, "GRANT_EXTRA_TIME", key=key),
        issue(parent, first, "GRANT_EXTRA_TIME", key=key),
    )
    report.check(
        "a repeated Idempotency-Key returns the same command (200)",
        one.status_code == CREATED
        and two.status_code == OK
        and one.json().get("id") == two.json().get("id"),
        f"{got(one)}, {got(two)}",
    )
    lock = issue(parent, first, "LOCK")
    unlock = issue(parent, first, "UNLOCK")
    need(
        "an offline LOCK and UNLOCK are issued (201)",
        (lock.status_code, unlock.status_code) == (CREATED, CREATED),
    )
    lock_id, unlock_id = str(lock.json()["id"]), str(unlock.json()["id"])
    report.check(
        "a LOCK issued while offline is SUPERSEDED by the later UNLOCK",
        command_status(parent, lock_id) == "SUPERSEDED",
    )
    before = list(agents["LOCK"].executions)
    agents["LOCK"].heartbeat()
    ran = agents["LOCK"].executions[len(before) :]
    report.check(
        "the next heartbeat executes the UNLOCK, never the superseded LOCK",
        unlock_id in ran and lock_id not in ran and command_status(parent, unlock_id) == "EXECUTED",
    )

    # ------------------------------------------------------------------ 5. offline: third computer
    third = devices["GRANT_EXTRA_TIME"]
    answers = [issue(parent, third, "GRANT_EXTRA_TIME") for _ in range(PER_MINUTE + 1)]
    accepted = [a for a in answers[:PER_MINUTE] if a.status_code == CREATED]
    last = answers[-1]
    report.check(
        "10 commands in a minute are accepted, the 11th is 429 with Retry-After",
        len(accepted) == PER_MINUTE
        and last.status_code == TOO_MANY
        and bool(last.headers.get("Retry-After")),
        got(last),
    )
    r = fleet.revoke(third)
    need("the parent revokes the third computer (200)", r.status_code == OK, got(r))
    statuses = [command_status(parent, str(a.json()["id"])) for a in accepted]
    report.check(
        "revoking the device closes its open commands (EXPIRED)",
        bool(statuses) and all(s == "EXPIRED" for s in statuses),
    )
    r = issue(parent, third, "LOCK")
    report.check("a new command for the revoked device is 409", r.status_code == CONFLICT, got(r))

    # ------------------------------------------------------------------ 3. (continued)
    remaining = (due - now()).total_seconds()
    if remaining > 0:
        report.say(f"  waiting {remaining:.0f} s for the LOCK's expiry")
        pause(remaining)
    late = agents["UNLOCK"].device_request(
        "POST",
        f"/device/commands/{late_id}/results",
        json_body={
            "outcome": "EXECUTED",
            "executed_at": now().isoformat().replace("+00:00", "Z"),
            "failure_code": None,
        },
    )
    report.check(
        "a result after the expiry is answered EXPIRED, unchanged",
        late.status_code == OK
        and late.json().get("status") == "EXPIRED"
        and command_status(parent, late_id) == "EXPIRED",
        f"{got(late)}",
    )

    # ------------------------------------------------------------------ 6. clean up
    ok = True
    for kind in KINDS:
        if devices[kind] != third:
            ok = ok and fleet.revoke(devices[kind]).status_code == OK
        ok = ok and fleet.remove(devices[kind]).status_code == NO_CONTENT
    report.check("the parent revokes and removes every smoke device", ok)
    fleet.release(report)  # before signing out; cleans_up repeats it if a step raised
    for account in (parent, admin):
        account.call("POST", "/auth/logout")
    count = connections()
    if count is not None:
        report.check(
            "every HTTP request went over one connection between idle waits",
            count <= 1 + idle_waits,
            f"{count} connection(s), {idle_waits} idle wait(s) of {KEEPALIVE_SEC:.0f} s or more",
        )
    report.say(
        "  now record: systemctl show ogk -p MemoryCurrent -p MemoryPeak; "
        "sudo du -b /var/lib/ogk/ogk.sqlite3"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--base", required=True, help="https://<host>")
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--evidence", type=Path, help="append the report to this file")
    args = parser.parse_args(argv)
    parts = urlsplit(args.base)
    if parts.scheme != "https" or not parts.hostname:
        parser.error("--base must be an https:// URL")

    report = Report6(args.evidence)
    password = getpass.getpass("Admin password (not echoed, not stored): ")
    counter = ConnectionCounter()
    transport = httpx.HTTPTransport(limits=client_limits())
    with (
        tempfile.TemporaryDirectory(prefix="ogk-us6-smoke-") as tmp,
        httpx.Client(
            base_url=f"https://{parts.netloc}",
            transport=transport,
            timeout=30,
            event_hooks={"response": [counter.track]},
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
                connections=counter.count,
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
