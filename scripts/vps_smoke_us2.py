"""US2 smoke test against a VPS deployment (docs/deployment/vps.md, step 11).

Run from the repository root; it drives the simulated agent in ``tests/agent_sim``:

    PYTHONPATH=. python scripts/vps_smoke_us2.py --base https://<host> \
        --admin-email <admin-email> --evidence docs/evidence/vps-us2.txt

Synthetic data only: it creates one parent ``smoke-us2-<run>@example.test`` with one child.
The operator types the admin password at its prompt; the password is never echoed or stored.

1. The existing administrator signs in (a US1 sign-in on an account from before the update).
2. The admin provisions the test parent, who changes the temporary password and signs in
   again with the new one (US1), then creates a child.
3. A pairing code with another consent text version is 422; with consent ``v1`` it is 201.
4. The simulated agent enrolls with the code; the used code is 400 PAIRING_CODE_INVALID.
5. Refresh rotates the tokens, also after a lost response retried with the same
   Idempotency-Key; a child-view token works on ``GET /child-view/me``.
6. The parent revokes the device. The agent's next call is 403 DEVICE_REVOKED and it wipes its
   state; the old refresh token is 403 DEVICE_REVOKED too. The parent removes the device.

Every request goes over ONE kept-alive connection, and the run fails if it had to reconnect: a
client behind a NAT with several outbound addresses keeps one source address that way.

It prints PASS/FAIL lines without tokens, passwords, codes, ids, e-mail addresses or the host
(shown as ``<host>``), and appends them to ``--evidence`` when given. The agent's state file is
kept in a temporary folder that is deleted at the end.
"""

from __future__ import annotations

import argparse
import getpass
import secrets
import sys
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from tests.agent_sim.client import AgentRevoked, Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.state import AgentState, StateStore

from scripts.smoke_devices import SmokeDevices, cleans_up

API = "/api/v1"
CONSENT_VERSION = "v1"
CODE_LENGTH = 8
OK = 200
CREATED = 201
NO_CONTENT = 204
BAD_REQUEST = 400
FORBIDDEN = 403
UNPROCESSABLE = 422


@dataclass
class Report:
    evidence: Path | None
    lines: list[str] = field(default_factory=list)
    failures: int = 0

    def say(self, text: str) -> None:
        print(text, flush=True)
        self.lines.append(text)

    def check(self, label: str, ok: bool, detail: str = "") -> bool:
        if not ok:
            self.failures += 1
        self.say(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f"  ({detail})" if detail else ""))
        return ok

    def finish(self) -> int:
        self.say(
            f"us2 smoke: {f'{self.failures} FAILED' if self.failures else 'all checks passed'}"
        )
        if self.evidence is not None:
            with self.evidence.open("a", encoding="utf-8") as out:
                out.write("\n".join(self.lines) + "\n\n")
        return 1 if self.failures else 0


class Abort(Exception):
    """A step the rest of the run depends on failed."""


def code_of(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        value = body["error"].get("code")
        return None if value is None else str(value)
    return None


def got(response: httpx.Response) -> str:
    return f"{response.status_code} {code_of(response) or ''}".strip()


def _cookie(response: httpx.Response, name: str) -> str:
    for header in response.headers.get_list("set-cookie"):
        key, _, rest = header.partition("=")
        if key.strip() == name:
            return rest.partition(";")[0]
    return ""


class Account:
    """A signed-in browser session; the cookie and CSRF token are sent explicitly."""

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.token = ""
        self.csrf = ""

    def login(self, email: str, password: str) -> httpx.Response:
        response = self.client.post(
            f"{API}/auth/login", json={"email": email, "password": password}
        )
        if response.status_code == OK:
            self.token = response.cookies.get("ogk_session") or _cookie(response, "ogk_session")
            self.csrf = str(response.json()["csrf_token"])
        # The shared cookie jar must not add a session cookie to the agent's calls.
        self.client.cookies.clear()
        return response

    def call(self, method: str, path: str, *, json: dict[str, Any] | None = None) -> httpx.Response:
        headers = {"Cookie": f"ogk_session={self.token}", "X-CSRF-Token": self.csrf}
        return self.client.request(method, f"{API}{path}", json=json, headers=headers)


@cleans_up
def run(  # noqa: PLR0915 - one linear scenario, kept in order for the evidence
    client: httpx.Client,
    admin_email: str,
    admin_password: str,
    report: Report,
    *,
    fleet: SmokeDevices,
    state_dir: Path,
    connections: Callable[[], int | None] = lambda: None,
) -> None:
    run_id = secrets.token_hex(4)
    started = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report.say(f"us2 smoke  run {run_id}  started {started}  base https://<host>")

    def need(label: str, ok: bool, detail: str = "") -> None:
        if not report.check(label, ok, detail):
            raise Abort(label)

    # US1 sign-in on an account from before the update.
    admin = Account(client)
    r = admin.login(admin_email, admin_password)
    need("US1: the existing administrator signs in", r.status_code == OK, got(r))
    r = admin.call("GET", "/auth/session")
    need("US1: GET /auth/session with that session is 200", r.status_code == OK, got(r))
    admin.csrf = str(r.json()["csrf_token"])  # GET /auth/session issues a fresh CSRF token

    email = f"smoke-us2-{run_id}@example.test"
    r = admin.call("POST", "/admin/parents", json={"email": email, "display_name": "Smoke US2"})
    need("admin provisions a synthetic parent (201)", r.status_code == CREATED, got(r))
    temporary = str(r.json()["temporary_password"])

    parent = Account(client)
    r = parent.login(email, temporary)
    need("parent signs in with the temporary password", r.status_code == OK, got(r))
    password = "Smoke-" + secrets.token_urlsafe(18)
    r = parent.call(
        "POST", "/auth/password", json={"current_password": temporary, "new_password": password}
    )
    need("parent changes the password (204)", r.status_code == NO_CONTENT, got(r))
    parent = Account(client)
    r = parent.login(email, password)
    need("US1: the parent signs in with the new password", r.status_code == OK, got(r))
    fleet.parent = parent

    r = parent.call(
        "POST",
        "/children",
        json={"display_name": "Smoke Kid", "age_band": "AGE_6_11", "time_zone": "Europe/Berlin"},
    )
    need("parent creates a child (201)", r.status_code == CREATED, got(r))
    child_id = str(r.json()["id"])

    # Pairing code with consent.
    codes = f"/children/{child_id}/enrollment-codes"
    r = parent.call(
        "POST", codes, json={"consent_acknowledged": True, "consent_text_version": "v0-unknown"}
    )
    report.check(
        "a code with another consent text version is 422",
        r.status_code == UNPROCESSABLE,
        got(r),
    )
    r = parent.call(
        "POST", codes, json={"consent_acknowledged": True, "consent_text_version": CONSENT_VERSION}
    )
    need("a code with consent v1 is 201", r.status_code == CREATED, got(r))
    code = str(r.json()["code"])
    report.check(
        "the code has 8 characters (shown as XXXX-XXXX)",
        len(code.replace("-", "")) == CODE_LENGTH,
    )

    # Enrollment with the simulated agent, over the same connection.
    store = StateStore(state_dir / "agent.json")
    fingerprint = f"fp-smoke-us2-{run_id}"
    agent = SimulatedAgent(HttpTransport(client), store, Computer(fingerprint, name="Smoke PC"))
    device_id = fleet.track(agent.enroll(code))
    saved = store.load()
    need(
        "the agent enrolls (201) and stores its identity and pinned signing key",
        saved.device_id == device_id
        and bool(saved.signing_public_key)
        and bool(saved.refresh_token),
    )
    r = HttpTransport(client).request(
        "POST",
        "/device/enrollments",
        json_body={
            "pairing_code": code,
            "device_fingerprint": f"{fingerprint}-b",
            "device_name": "Other",
            "agent_version": "1.0.0-sim",
            "os_version": "Windows 11 23H2",
        },
    )
    report.check(
        "the used code is refused with 400 PAIRING_CODE_INVALID",
        (r.status_code, code_of(r)) == (BAD_REQUEST, "PAIRING_CODE_INVALID"),
        got(r),
    )

    # Refresh: rotation, then a lost response retried with the same Idempotency-Key.
    first = agent.state.refresh_token
    agent.refresh()
    report.check("refresh rotates the refresh token", agent.state.refresh_token != first)
    before = agent.state.refresh_token
    agent.refresh(lose_response=True)
    report.check(
        "a lost-response retry with the same Idempotency-Key gets a fresh pair",
        agent.state.refresh_token not in (None, before),
    )
    agent.refresh()
    report.check("the re-issued pair refreshes again (no lockout)", True)
    tray = agent.child_view_token()
    r = client.get(f"{API}/child-view/me", headers={"Authorization": f"Bearer {tray}"})
    report.check(
        "child-view token works on GET /child-view/me",
        r.status_code == OK and r.json().get("device_id") == device_id,
        got(r),
    )
    r = parent.call("GET", f"/devices/{device_id}")
    report.check(
        "the parent sees the device ACTIVE",
        r.status_code == OK and r.json().get("status") == "ACTIVE",
        got(r),
    )

    # Revoke -> 403 DEVICE_REVOKED -> wipe.
    stale = agent.state.refresh_token
    r = fleet.revoke(device_id)
    need("the parent revokes the device (200)", r.status_code == OK, got(r))
    try:
        agent.child_view_token()
        revoked = False
    except AgentRevoked:
        revoked = True
    report.check("the agent's next call is 403 DEVICE_REVOKED", revoked)
    report.check(
        "the agent wiped its state (only 'removed by parent' kept)",
        agent.state == AgentState(removed_by_parent=True)
        and store.load() == AgentState(removed_by_parent=True)
        and device_id.encode() not in store.path.read_bytes(),
    )
    r = client.post(
        f"{API}/device/tokens/refresh",
        json={"device_id": device_id, "refresh_token": stale, "device_fingerprint": fingerprint},
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    report.check(
        "the old refresh token answers 403 DEVICE_REVOKED",
        (r.status_code, code_of(r)) == (FORBIDDEN, "DEVICE_REVOKED"),
        got(r),
    )
    r = parent.call("GET", f"/devices/{device_id}")
    report.check(
        "the parent sees the device REVOKED",
        r.status_code == OK and r.json().get("status") == "REVOKED",
        got(r),
    )
    r = fleet.remove(device_id)
    report.check("the parent removes the device (204)", r.status_code == NO_CONTENT, got(r))

    fleet.release(report)  # before signing out; cleans_up repeats it if a step raised
    for account in (parent, admin):
        account.call("POST", "/auth/logout")
    count = connections()
    if count is not None:
        report.check("every request went over one connection", count == 1, f"{count} connection(s)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--base", required=True, help="https://<host>")
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--evidence", type=Path, help="append the report to this file")
    args = parser.parse_args(argv)
    parts = urlsplit(args.base)
    if parts.scheme != "https" or not parts.hostname:
        parser.error("--base must be an https:// URL")

    report = Report(args.evidence)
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
        tempfile.TemporaryDirectory(prefix="ogk-us2-smoke-") as tmp,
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
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
