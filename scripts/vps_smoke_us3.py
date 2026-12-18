"""US3 smoke test against a VPS deployment (docs/deployment/vps.md, step 11; task T329).

Run from the repository root; it drives the simulated agent in ``tests/agent_sim``:

    PYTHONPATH=. python scripts/vps_smoke_us3.py --base https://<host> \
        --admin-email <admin-email> --evidence docs/evidence/vps-us3.txt

Synthetic data only: it creates one parent ``smoke-us3-<run>@example.test`` with one child.
The operator types the admin password at its prompt; the password is never echoed or stored.

1. The administrator signs in and provisions the test parent, who sets a password and creates a
   child. The child has its default policy, version 1.
2. The simulated agent enrolls and opens the device WebSocket with the access token in the
   ``Authorization`` header (``hello``); a heartbeat over the socket applies revision 1.
3. The parent publishes version 2; the socket receives ``policy.updated``; the agent fetches the
   signed envelope, verifies it with the key pinned at enrollment and applies revision 2.
4. The same fetch with ``If-None-Match`` is 304.
5. A heartbeat with today's usage shows in the parent's device view.
6. An override is set and then removed; each raises the revision by one and is pushed.
7. The child view shows the governing policy and its history: every parent change with a source
   address, as the parent sees it, and every SYSTEM record without one (Contract Pack v1.6.0).
8. The parent revokes the device: the socket closes with ``4403``, the agent wipes its state,
   and the old access token is 403 DEVICE_REVOKED on REST. The parent removes the device.

Exactly one HTTP connection (kept alive; the run fails if it had to reconnect) plus one
WebSocket. It prints PASS/FAIL lines without tokens, passwords, codes, ids, e-mail addresses or
the host (shown as ``<host>``), and appends them to ``--evidence`` when given. The agent's state
file is kept in a temporary folder that is deleted at the end.
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import json
import secrets
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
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
    WsSession,
    WsTransport,
)
from tests.agent_sim.state import AgentState, StateStore

from scripts.smoke_devices import SmokeDevices, cleans_up
from scripts.vps_smoke_us2 import API, CREATED, NO_CONTENT, OK, Abort, Account, Report, code_of, got

CONSENT_VERSION = "v1"
TIME_ZONE = "Europe/Berlin"
NOT_MODIFIED = 304
FORBIDDEN = 403
USED_SEC = 600
WS_TIMEOUT_SEC = 30.0
CATEGORIES = (
    "EDUCATION",
    "ENTERTAINMENT",
    "SOCIAL_NETWORKING",
    "GAMING",
    "AGE_INAPPROPRIATE",
    "UNCLASSIFIED",
)
DAY = "0" * 12 + "1" * 32 + "0" * 4


def content(weekday_quota_min: int) -> dict[str, Any]:
    """A valid policy content (the default profile with another weekday quota)."""
    return {
        "weekday_quota_min": weekday_quota_min,
        "weekend_quota_min": 180,
        "schedule_slots": DAY * 7,
        "safesearch_enabled": True,
        "categories": {c: "BLOCK" if c == "AGE_INAPPROPRIATE" else "ALLOW" for c in CATEGORIES},
        "applications": [],
        "domains": [],
    }


class Report3(Report):
    def finish(self) -> int:
        self.say(
            f"us3 smoke: {f'{self.failures} FAILED' if self.failures else 'all checks passed'}"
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
    report.say(f"us3 smoke  run {run_id}  started {started}  base https://<host>")

    def need(label: str, ok: bool, detail: str = "") -> None:
        if not report.check(label, ok, detail):
            raise Abort(label)

    admin = Account(client)
    r = admin.login(admin_email, admin_password)
    need("the administrator signs in", r.status_code == OK, got(r))
    r = admin.call("GET", "/auth/session")
    need("GET /auth/session is 200", r.status_code == OK, got(r))
    admin.csrf = str(r.json()["csrf_token"])
    email = f"smoke-us3-{run_id}@example.test"
    r = admin.call("POST", "/admin/parents", json={"email": email, "display_name": "Smoke US3"})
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
    r = parent.call("GET", f"/children/{child_id}/policy")
    need(
        "the new child has the default policy, version 1",
        r.status_code == OK and r.json().get("version") == 1 and r.json().get("scope") == "CHILD",
        got(r),
    )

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
        Computer(f"fp-smoke-us3-{run_id}", name="Smoke PC"),
        ws=ws,
        today=today or (lambda: dt.datetime.now(ZoneInfo(TIME_ZONE)).date()),
    )
    device_id = fleet.track(agent.enroll(str(r.json()["code"])))
    need("the agent enrolls and pins the signing key", bool(agent.state.signing_public_key))

    with agent.socket() as sock:
        report.check("the WebSocket opens with the header token (hello)", bool(sock.hello))
        need(
            "a heartbeat over the socket applies revision 1",
            # Contract Pack v1.4.0: the agent sends that heartbeat at once on connecting.
            sock.connected_heartbeat == "applied" and agent.state.applied_revision == 1,
        )

        r = parent.call(
            "POST",
            f"/children/{child_id}/policy/versions",
            json={"expected_version": 1, "content": content(90)},
        )
        need("the parent publishes version 2 (201)", r.status_code == CREATED, got(r))
        outcome = sock.pump()
        policy = agent.enforced_policy() or {}
        need(
            "policy.updated arrives; the signed fetch verifies with the pinned key and applies",
            outcome == "policy-applied"
            and agent.state.applied_revision == 2  # noqa: PLR2004
            and policy.get("screen_time", {}).get("weekday_quota_min") == 90,  # noqa: PLR2004
            outcome,
        )
        r = client.get(
            f"{API}/device/policy",
            headers={
                "Authorization": f"Bearer {agent.state.access_token}",
                "If-None-Match": agent.state.policy_etag or "",
            },
        )
        report.check(
            "the same fetch with If-None-Match is 304", r.status_code == NOT_MODIFIED, got(r)
        )

        report.check(
            "a heartbeat with today's usage is in sync",
            sock.heartbeat(used_sec=USED_SEC) == "in-sync",
        )
        r = parent.call("GET", f"/devices/{device_id}")
        connectivity = r.json().get("connectivity", {}) if r.status_code == OK else {}
        report.check(
            "the device view shows today's usage and the applied revision",
            connectivity.get("used_today_sec") == USED_SEC
            and connectivity.get("applied_effective_revision") == 2,  # noqa: PLR2004
            got(r),
        )

        r = parent.call(
            "POST",
            f"/devices/{device_id}/policy/versions",
            json={"expected_version": 0, "content": content(45)},
        )
        report.check("the parent sets an override (201)", r.status_code == CREATED, got(r))
        report.check(
            "the override is pushed and applied (revision 3)",
            sock.pump() == "policy-applied" and agent.state.applied_revision == 3,  # noqa: PLR2004
        )
        r = parent.call("DELETE", f"/devices/{device_id}/policy")
        report.check("the parent removes the override (204)", r.status_code == NO_CONTENT, got(r))
        report.check(
            "the removal is pushed and applied (revision 4)",
            sock.pump() == "policy-applied" and agent.state.applied_revision == 4,  # noqa: PLR2004
        )

        tray = {"Authorization": f"Bearer {agent.child_view_token()}"}
        r = client.get(f"{API}/child-view/policy", headers=tray)
        report.check(
            "the child view shows the child policy, version 2",
            r.status_code == OK and r.json().get("version") == 2,  # noqa: PLR2004
            got(r),
        )
        r = client.get(f"{API}/child-view/policy-history", headers=tray)
        items = r.json().get("items", []) if r.status_code == OK else []
        report.check(
            "the child's policy history lists the changes, every parent change with a source"
            " address and every SYSTEM record without one",
            len(items) >= 4  # noqa: PLR2004
            and all(
                (item.get("source_ip") is None) == (item.get("actor_role") == "SYSTEM")
                for item in items
            ),
            f"{got(r)}, {len(items)} records",
        )

        old_token = agent.state.access_token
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
    r = client.get(f"{API}/device/policy", headers={"Authorization": f"Bearer {old_token}"})
    report.check(
        "the old access token is 403 DEVICE_REVOKED",
        (r.status_code, code_of(r)) == (FORBIDDEN, "DEVICE_REVOKED"),
        got(r),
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


class _Closed(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class _RealSession:
    """``WsSession`` over a ``websockets`` synchronous client connection."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def send_json(self, data: Any) -> None:
        self._connection.send(json.dumps(data))

    def receive_json(self) -> Any:
        from websockets.exceptions import ConnectionClosed  # noqa: PLC0415

        try:
            return json.loads(self._connection.recv(timeout=WS_TIMEOUT_SEC))
        except ConnectionClosed as exc:
            raise _Closed(exc.rcvd.code if exc.rcvd is not None else 1006) from None

    def close(self, code: int = 1000) -> None:
        self._connection.close(code)


def real_websocket(netloc: str) -> WsTransport:
    """The device WebSocket on ``wss://<netloc>`` (certificate checked against the system CAs)."""
    from websockets.sync.client import connect  # noqa: PLC0415

    @contextmanager
    def open_socket(path: str, headers: dict[str, str]) -> Iterator[WsSession]:
        with connect(
            f"wss://{netloc}{path}", additional_headers=headers, open_timeout=15, max_size=65536
        ) as connection:
            yield _RealSession(connection)

    return WsTransport(open_socket)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--base", required=True, help="https://<host>")
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--evidence", type=Path, help="append the report to this file")
    args = parser.parse_args(argv)
    parts = urlsplit(args.base)
    if parts.scheme != "https" or not parts.hostname:
        parser.error("--base must be an https:// URL")

    report = Report3(args.evidence)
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
        tempfile.TemporaryDirectory(prefix="ogk-us3-smoke-") as tmp,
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
