"""US4 smoke test against a VPS deployment (docs/deployment/vps.md, step 11; task T347).

Run from the repository root after the update; it drives the simulated agent in
``tests/agent_sim``:

    PYTHONPATH=. python scripts/vps_smoke_us4.py --base https://<host> \
        --admin-email <admin-email> --evidence docs/evidence/vps-us4.txt

Synthetic data only: one parent ``smoke-us4-<run>@example.test`` with one child. The operator
types the admin password at its prompt; the password is never echoed or stored.

1. The administrator provisions the test parent, who sets a password and creates a child.
2. ``GET /domain-categories``: the five classified categories, each with at least 20 domains,
   and ``UNCLASSIFIED`` with none.
3. ``GET /domain-classifications/m.youtube.com`` answers ``youtube.com`` with the category of
   ``youtube.com``; an IP literal is 422 ``INVALID_HOSTNAME``.
4. The simulated agent enrolls and opens the device WebSocket (``hello``); its heartbeat at
   once applies revision 1. The document's dataset revision is at least 1.
5. The parent publishes a policy blocking ``GAMING`` and allowing one host by rule; the socket
   receives ``policy.updated``; the signed fetch verifies with the key pinned at enrollment.
   The document lists the ``GAMING`` domains with ``BLOCK`` and its ``precedence`` is the
   Contract Pack v1.4.0 order.
6. ``exemptions[]`` (with label and purpose) is in the parent's policy view and is the same in
   the child view.
7. The simulated evaluator allows the rule's host, and blocks it during a blocked schedule slot
   (``SCHEDULE_OR_QUOTA``: time limits are absolute).
8. The parent revokes the device: the socket closes with ``4403`` and the agent wipes its
   state. The parent removes the device.

Exactly one HTTP connection (kept alive; the run fails if it had to reconnect) plus one
WebSocket. It prints PASS/FAIL lines without tokens, passwords, codes, ids, e-mail addresses or
the host (shown as ``<host>``), and appends them to ``--evidence`` when given. The agent's state
file is kept in a temporary folder that is deleted at the end.
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import secrets
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from tests.agent_sim.client import AgentRevoked, Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.enforcement import LockState, decide_host
from tests.agent_sim.state import AgentState, StateStore

from scripts.smoke_devices import SmokeDevices, cleans_up
from scripts.vps_smoke_us2 import API, CREATED, NO_CONTENT, OK, Abort, Account, Report, code_of, got
from scripts.vps_smoke_us3 import CONSENT_VERSION, TIME_ZONE, WsTransport, real_websocket

UNPROCESSABLE = 422
MIN_PER_CATEGORY = 20
CLASSIFIED = ("EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE")
PRECEDENCE_V140 = [
    "EXEMPTION",
    "LOCK_COMMAND",
    "SCHEDULE_OR_QUOTA",
    "ALLOW_RULE",
    "BLOCK_RULE",
    "CATEGORY_BLOCK",
    "DEFAULT_ALLOW",
]
ALLOWED_HOST = "allowed-site.example"
IP_LITERAL = "192.0.2.10"  # TEST-NET-1
DAY = "0" * 12 + "1" * 32 + "0" * 4
EXEMPTION_KEYS = {"id", "kind", "value", "include_subdomains", "purpose", "label"}


def content() -> dict[str, Any]:
    """The default profile, ``GAMING`` blocked, and one host allowed by rule."""
    blocked = {"AGE_INAPPROPRIATE", "GAMING"}
    return {
        "weekday_quota_min": 120,
        "weekend_quota_min": 180,
        "schedule_slots": DAY * 7,
        "safesearch_enabled": True,
        "categories": {
            c: "BLOCK" if c in blocked else "ALLOW" for c in (*CLASSIFIED, "UNCLASSIFIED")
        },
        "applications": [],
        "domains": [
            {
                "action": "ALLOW",
                "domain": ALLOWED_HOST,
                "include_subdomains": False,
                "reason": "Smoke test",
            }
        ],
    }


class Report4(Report):
    def finish(self) -> int:
        self.say(
            f"us4 smoke: {f'{self.failures} FAILED' if self.failures else 'all checks passed'}"
        )
        if self.evidence is not None:
            with self.evidence.open("a", encoding="utf-8") as out:
                out.write("\n".join(self.lines) + "\n\n")
        return 1 if self.failures else 0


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
    today: Callable[[], dt.date] | None = None,
    connections: Callable[[], int | None] = lambda: None,
) -> None:
    run_id = secrets.token_hex(4)
    started = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report.say(f"us4 smoke  run {run_id}  started {started}  base https://<host>")

    def need(label: str, ok: bool, detail: str = "") -> None:
        if not report.check(label, ok, detail):
            raise Abort(label)

    # 1. accounts
    admin = Account(client)
    r = admin.login(admin_email, admin_password)
    need("the administrator signs in", r.status_code == OK, got(r))
    r = admin.call("GET", "/auth/session")
    need("GET /auth/session is 200", r.status_code == OK, got(r))
    admin.csrf = str(r.json()["csrf_token"])
    email = f"smoke-us4-{run_id}@example.test"
    r = admin.call("POST", "/admin/parents", json={"email": email, "display_name": "Smoke US4"})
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

    # 2. categories
    r = parent.call("GET", "/domain-categories")
    counts = {c["code"]: c["classified_domains"] for c in r.json()} if r.status_code == OK else {}
    report.check(
        f"/domain-categories: each classified category lists >= {MIN_PER_CATEGORY} domains",
        all(counts.get(code, 0) >= MIN_PER_CATEGORY for code in CLASSIFIED)
        and counts.get("UNCLASSIFIED") == 0,
        f"{got(r)}, {dict(sorted(counts.items()))}",
    )

    # 3. lookup
    r = parent.call("GET", "/domain-classifications/youtube.com")
    base = r.json() if r.status_code == OK else {}
    r = parent.call("GET", "/domain-classifications/m.youtube.com")
    sub = r.json() if r.status_code == OK else {}
    report.check(
        "lookup m.youtube.com answers youtube.com with the category of youtube.com",
        sub.get("domain") == "youtube.com"
        and sub.get("category") == base.get("category")
        and base.get("category") not in (None, "UNCLASSIFIED"),
        f"{got(r)}, {sub.get('category')}",
    )
    r = parent.call("GET", f"/domain-classifications/{IP_LITERAL}")
    details = r.json().get("error", {}).get("details", []) if r.status_code == UNPROCESSABLE else []
    report.check(
        "lookup of an IP literal is 422 INVALID_HOSTNAME",
        (r.status_code, code_of(r)) == (UNPROCESSABLE, "VALIDATION_FAILED")
        and any(d.get("issue") == "INVALID_HOSTNAME" for d in details),
        got(r),
    )

    # 4. agent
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
        Computer(f"fp-smoke-us4-{run_id}", name="Smoke PC"),
        ws=ws,
        today=today or (lambda: dt.datetime.now(ZoneInfo(TIME_ZONE)).date()),
    )
    device_id = fleet.track(agent.enroll(str(r.json()["code"])))
    need("the agent enrolls and pins the signing key", bool(agent.state.signing_public_key))

    with agent.socket() as sock:
        report.check("the WebSocket opens with the header token (hello)", bool(sock.hello))
        need(
            "the heartbeat at once on connecting applies revision 1",
            sock.connected_heartbeat == "applied" and agent.state.applied_revision == 1,
        )
        document = agent.enforced_policy() or {}
        report.check(
            "the document's dataset revision is >= 1",
            int(document.get("classification_revision", 0)) >= 1,
            f"revision {document.get('classification_revision')}",
        )

        # 5. a category blocked: its domains in the signed document
        r = parent.call(
            "POST",
            f"/children/{child_id}/policy/versions",
            json={"expected_version": 1, "content": content()},
        )
        need(
            "the parent publishes a policy blocking GAMING (201)", r.status_code == CREATED, got(r)
        )
        outcome = sock.pump()
        need(
            "policy.updated arrives; the signed fetch verifies with the pinned key and applies",
            outcome == "policy-applied" and agent.state.applied_revision == 2,  # noqa: PLR2004
            outcome,
        )
        document = agent.enforced_policy() or {}
        gaming = document.get("categories", {}).get("GAMING", {})
        report.check(
            "the signed document blocks GAMING and lists its domains",
            gaming.get("action") == "BLOCK" and len(gaming.get("domains", [])) >= MIN_PER_CATEGORY,
            f"{len(gaming.get('domains', []))} domains",
        )
        report.check(
            "precedence is the Contract Pack v1.4.0 order",
            document.get("precedence") == PRECEDENCE_V140,
        )

        # 6. exemptions in the parent and child views
        r = parent.call("GET", f"/children/{child_id}/policy")
        parent_exemptions = r.json().get("exemptions") if r.status_code == OK else None
        report.check(
            "the parent's policy view lists exemptions[] with label and purpose",
            bool(parent_exemptions)
            and all(set(e) == EXEMPTION_KEYS for e in parent_exemptions or []),
            f"{got(r)}, {len(parent_exemptions or [])} exemptions",
        )
        tray = {"Authorization": f"Bearer {agent.child_view_token()}"}
        r = client.get(f"{API}/child-view/policy", headers=tray)
        child_exemptions = r.json().get("exemptions") if r.status_code == OK else None
        report.check(
            "the child view lists the same exemptions",
            child_exemptions == parent_exemptions and bool(child_exemptions),
            got(r),
        )

        # 7. the simulated evaluator: time limits are absolute
        free = decide_host(document, ALLOWED_HOST, LockState())
        locked = decide_host(document, ALLOWED_HOST, LockState(schedule_restricted=True))
        report.check(
            "an allowed host is blocked during a blocked schedule slot (simulated evaluator)",
            (free.allowed, free.kind) == (True, "ALLOW_RULE")
            and (locked.allowed, locked.kind) == (False, "SCHEDULE_OR_QUOTA"),
            f"{free.kind} -> {locked.kind}",
        )

        # 8. revoke
        r = fleet.revoke(device_id)
        need("the parent revokes the device (200)", r.status_code == OK, got(r))
        try:
            sock.pump()
            closed = False
        except AgentRevoked:
            closed = True
        report.check("the socket closes with 4403", closed)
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--base", required=True, help="https://<host>")
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--evidence", type=Path, help="append the report to this file")
    args = parser.parse_args(argv)
    parts = urlsplit(args.base)
    if parts.scheme != "https" or not parts.hostname:
        parser.error("--base must be an https:// URL")

    report = Report4(args.evidence)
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
        tempfile.TemporaryDirectory(prefix="ogk-us4-smoke-") as tmp,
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
