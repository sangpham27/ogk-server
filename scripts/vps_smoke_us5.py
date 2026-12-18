"""US5 smoke test against a VPS deployment (docs/deployment/vps.md, step 11; task T366).

Run from the repository root after the update; it drives the simulated agent in
``tests/agent_sim``:

    PYTHONPATH=. python scripts/vps_smoke_us5.py --base https://<host> \
        --admin-email <admin-email> --evidence docs/evidence/vps-us5.txt

Synthetic data only: one parent ``smoke-us5-<run>@example.test`` with one child. The operator
types the admin password at its prompt; the password is never echoed or stored.

1. The administrator provisions the test parent, who sets a password and creates a child.
2. The simulated agent enrolls and fetches its signed policy over REST.
3. A batch of nine valid events, one of each type, is ``ACCEPTED``; the same batch again is
   ``DUPLICATE`` for every event.
4. A mixed batch: a valid event, one with a per-run sentinel in a prohibited field
   (``REJECTED PROHIBITED_FIELD``) and one with the sentinel in an invalid subject
   (``REJECTED INVALID_SUBJECT``). Only outcomes are reported, and the sentinel never appears in
   a response. The sentinel's run id is printed, so the operator can count it in the service log
   (vps.md: it must be 0).
5. 501 events are 413 ``BATCH_TOO_LARGE``; a repeated ``event_id`` is 422 ``MALFORMED_BATCH``;
   an event naming another device is ``REJECTED DEVICE_MISMATCH``.
6. One batch of 500 valid events, timed (research R-63).
7. The parent revokes the device: the next upload is 403 ``DEVICE_REVOKED`` and the agent wipes
   its state. The parent removes the device.

Exactly one HTTP connection (kept alive; the run fails if it had to reconnect), no WebSocket. It
prints PASS/FAIL lines without tokens, passwords, codes, ids, e-mail addresses, event content or
the host (shown as ``<host>``), and appends them to ``--evidence`` when given. It never reads the
server's disk: it ends with a reminder to record ``df`` and the database size. The agent's state
file is kept in a temporary folder that is deleted at the end.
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

import httpx
from tests.agent_sim.client import AgentRevoked, Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.events import EventSchedule
from tests.agent_sim.state import AgentState, StateStore

from scripts.smoke_devices import SmokeDevices, cleans_up
from scripts.vps_smoke_us2 import CREATED, NO_CONTENT, OK, Abort, Account, Report, code_of, got
from scripts.vps_smoke_us3 import CONSENT_VERSION, TIME_ZONE

UNPROCESSABLE = 422
TOO_LARGE = 413
EVENTS = "/device/event-batches"
MAX_BATCH = 500
MIX = (
    ("app_start", "minecraft.exe", 0),
    ("app_stop", "minecraft.exe", 1800),
    ("domain_query", "example.org", 0),
    ("blocked_app", "game.exe", 0),
    ("blocked_domain", "example.net", 0),
    ("quota_warning", "", 0),
    ("locked", "minecraft.exe", 0),
    ("unlock_request", "", 0),
    ("override_granted", "", 0),
)


class Report5(Report):
    def finish(self) -> int:
        self.say(
            f"us5 smoke: {f'{self.failures} FAILED' if self.failures else 'all checks passed'}"
        )
        if self.evidence is not None:
            with self.evidence.open("a", encoding="utf-8") as out:
                out.write("\n".join(self.lines) + "\n\n")
        return 1 if self.failures else 0


class Uploads:
    """Builds events for the enrolled agent and posts batches as it would."""

    def __init__(self, agent: SimulatedAgent, now: Callable[[], dt.datetime]) -> None:
        self.agent = agent
        self.now = now

    def event(self, kind: str, subject: str, duration: int, **changes: Any) -> dict[str, Any]:
        cache = self.agent.state.policy_cache or {}
        body = {
            "ts": self.now().astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "device_id": self.agent.state.device_id,
            "child_id": self.agent.state.child_id,
            "type": kind,
            "subject": subject,
            "duration_sec": duration,
            "policy_id": cache.get("source", {}).get("policy_id"),
        }
        body.update(changes)
        return body

    def valid(self, n: int) -> list[dict[str, Any]]:
        return [
            {"event_id": str(uuid.uuid4()), "event": self.event(*MIX[i % len(MIX)])}
            for i in range(n)
        ]

    def post(self, entries: list[dict[str, Any]]) -> httpx.Response:
        body = {"batch_id": str(uuid.uuid4()), "events": entries}
        return self.agent.device_request("POST", EVENTS, json_body=body)


def outcomes(response: httpx.Response) -> list[tuple[str, str | None]]:
    if response.status_code != OK:
        return []
    return [(r["outcome"], r.get("reason")) for r in response.json().get("results", [])]


def provision(client: Any, admin_email: str, admin_password: str, run_id: str, need: Any) -> Any:
    """The admin provisions a synthetic parent, who sets a password and creates a child."""
    admin = Account(client)
    r = admin.login(admin_email, admin_password)
    need("the administrator signs in", r.status_code == OK, got(r))
    r = admin.call("GET", "/auth/session")
    need("GET /auth/session is 200", r.status_code == OK, got(r))
    admin.csrf = str(r.json()["csrf_token"])
    email = f"smoke-us5-{run_id}@example.test"
    r = admin.call("POST", "/admin/parents", json={"email": email, "display_name": "Smoke US5"})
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
    r = parent.call(
        "POST",
        "/children",
        json={"display_name": "Smoke Kid", "age_band": "AGE_6_11", "time_zone": TIME_ZONE},
    )
    need("parent creates a child (201)", r.status_code == CREATED, got(r))
    return admin, parent, str(r.json()["id"])


@cleans_up
def run(  # noqa: PLR0915 - one linear scenario, kept in order for the evidence
    client: Any,
    admin_email: str,
    admin_password: str,
    report: Report,
    *,
    fleet: SmokeDevices,
    state_dir: Path,
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    connections: Callable[[], int | None] = lambda: None,
) -> str:
    """Run the scenario; returns the sentinel's run id."""
    run_id = secrets.token_hex(4)
    sentinel_id = secrets.token_hex(6)
    sentinel = f"zqsentinel{sentinel_id}"
    started = now().strftime("%Y-%m-%dT%H:%M:%SZ")
    report.say(f"us5 smoke  run {run_id}  started {started}  base https://<host>")
    report.say(f"  sentinel run id: {sentinel_id}  (count it in the service log: expect 0)")

    def need(label: str, ok: bool, detail: str = "") -> None:
        if not report.check(label, ok, detail):
            raise Abort(label)

    # 1. accounts
    admin, parent, child_id = provision(client, admin_email, admin_password, run_id, need)
    fleet.parent = parent

    # 2. agent
    r = parent.call(
        "POST",
        f"/children/{child_id}/enrollment-codes",
        json={"consent_acknowledged": True, "consent_text_version": CONSENT_VERSION},
    )
    need("a pairing code (201)", r.status_code == CREATED, got(r))
    store = StateStore(state_dir / "agent.json")
    agent = SimulatedAgent(
        HttpTransport(client),
        store,
        Computer(f"fp-smoke-us5-{run_id}", name="Smoke PC"),
        events=EventSchedule(now),
    )
    device_id = fleet.track(agent.enroll(str(r.json()["code"])))
    need("the agent enrolls", bool(agent.state.signing_public_key))
    need("the agent fetches and verifies its policy", agent.sync_policy() == "applied")
    uploads = Uploads(agent, now)

    # 3. a valid batch, then the same batch again
    batch = uploads.valid(len(MIX))
    r = uploads.post(batch)
    report.check(
        "a batch with one valid event of each of the 9 types is ACCEPTED",
        outcomes(r) == [("ACCEPTED", None)] * len(MIX),
        got(r),
    )
    r = uploads.post(batch)
    report.check(
        "the same batch again is DUPLICATE for every event",
        outcomes(r) == [("DUPLICATE", None)] * len(MIX),
        got(r),
    )

    # 4. a mixed batch carrying the sentinel: outcomes only
    mixed = [
        *uploads.valid(1),
        {
            "event_id": str(uuid.uuid4()),
            "event": {**uploads.event(*MIX[0]), "window_title": sentinel},
        },
        {
            "event_id": str(uuid.uuid4()),
            "event": uploads.event("app_start", f"C:\\Users\\{sentinel}\\game.exe", 0),
        },
    ]
    r = uploads.post(mixed)
    report.check(
        "a mixed batch is answered per event: ACCEPTED, PROHIBITED_FIELD, INVALID_SUBJECT",
        outcomes(r)
        == [
            ("ACCEPTED", None),
            ("REJECTED", "PROHIBITED_FIELD"),
            ("REJECTED", "INVALID_SUBJECT"),
        ],
        got(r),
    )
    report.check("the sentinel appears in no response", sentinel not in r.text)

    # 5. envelope refusals and ownership
    r = uploads.post(uploads.valid(MAX_BATCH + 1))
    report.check(
        "501 events are 413 BATCH_TOO_LARGE",
        (r.status_code, code_of(r)) == (TOO_LARGE, "BATCH_TOO_LARGE"),
        got(r),
    )
    twice = uploads.valid(1)
    r = uploads.post([*twice, *twice])
    report.check(
        "a repeated event_id is 422 MALFORMED_BATCH",
        (r.status_code, code_of(r)) == (UNPROCESSABLE, "MALFORMED_BATCH"),
        got(r),
    )
    foreign = {
        "event_id": str(uuid.uuid4()),
        "event": uploads.event(*MIX[0], device_id=str(uuid.uuid4())),
    }
    r = uploads.post([foreign])
    report.check(
        "an event naming another device is REJECTED DEVICE_MISMATCH",
        outcomes(r) == [("REJECTED", "DEVICE_MISMATCH")],
        got(r),
    )

    # 6. one 500-event batch, timed
    full = uploads.valid(MAX_BATCH)
    began = time.perf_counter()
    r = uploads.post(full)
    elapsed = time.perf_counter() - began
    accepted = r.json().get("summary", {}).get("accepted") if r.status_code == OK else None
    report.check(
        "a batch of 500 valid events is ACCEPTED",
        accepted == MAX_BATCH,
        f"{got(r)}, {elapsed:.3f} s for the request",
    )

    # 7. revoke, then remove
    agent.record_event("app_start", "minecraft.exe")
    r = fleet.revoke(device_id)
    need("the parent revokes the device (200)", r.status_code == OK, got(r))
    try:
        agent.upload_events(reconnected=True)
        refused = False
    except AgentRevoked:
        refused = True
    report.check("an upload after the revoke is 403 DEVICE_REVOKED", refused)
    report.check(
        "the agent wiped its state",
        agent.state == AgentState(removed_by_parent=True)
        and device_id.encode() not in store.path.read_bytes(),
    )
    r = fleet.remove(device_id)
    report.check("the parent removes the device (204)", r.status_code == NO_CONTENT, got(r))

    fleet.release(report)  # before signing out; cleans_up repeats it if a step raised
    for account in (parent, admin):
        account.call("POST", "/auth/logout")
    count = connections()
    if count is not None:
        report.check(
            "every HTTP request went over one connection", count == 1, f"{count} connection(s)"
        )
    return sentinel_id


REMINDER = (
    "  now record on the VPS (numbers only; compare with vps.md 'Disk budget', 24 GB disk,"
    " about 40 devices with the backups on it): df -h /var/lib/ogk /var/backups/ogk ;"
    " sudo du -b /var/lib/ogk/ogk.sqlite3 ;"
    " and count the sentinel run id in journalctl -u ogk since the start (expect 0)"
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

    report = Report5(args.evidence)
    password = getpass.getpass("Admin password (not echoed, not stored): ")
    streams: set[int] = set()

    def track(response: httpx.Response) -> None:
        stream = response.extensions.get("network_stream")
        if stream is not None:
            streams.add(id(stream))

    transport = httpx.HTTPTransport(
        limits=httpx.Limits(max_connections=1, max_keepalive_connections=1)
    )
    with (
        tempfile.TemporaryDirectory(prefix="ogk-us5-smoke-") as tmp,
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
    report.say(REMINDER)
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
