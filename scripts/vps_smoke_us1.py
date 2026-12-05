"""US1 smoke test against a VPS deployment (docs/deployment/vps.md, step 11).

Standard library only, so it also runs on the server itself for the second-client check.
Synthetic accounts only: every e-mail address ends in ``@example.test``.

Parts, run in this order (the waits are real time; the server's clock cannot be faked):

  part1          Q1 isolation, Q2 lockout, CSRF 403; starts the idle timer.  Prompts for the
                 admin password (never echoed, never stored).
  part2          >= 31 min after part1: idle session -> 401; the lock has ended; the failure
                 counter was reset (4 failures do not lock).
  part3          >= 15 min after part2: client-ip.md step 5 with forged X-Forwarded-For values,
                 then nginx's own hashing-route limit (429 RATE_LIMITED, proxy message).
                 Then run scripts/vps_ip_census.py on the server: no forged address recorded.
  second-client  Run on a second machine (the server itself works) within 15 min of part3:
                 one attempt from a different address is not rate limited.

Each part sends all its requests over one kept-alive connection, so a client behind a NAT with
several outbound addresses still leaves from one address (part3 fails if it had to reconnect).

Each part prints PASS/FAIL lines without tokens, passwords, e-mail addresses or client addresses,
and appends them to ``--evidence`` when given. The real hostname is shown as ``<host>``.
State between parts (test-account passwords and one session) is kept in ``--state`` (default
``~/.ogk-vps-smoke.json``); delete it when the run is over and never commit it.
"""

from __future__ import annotations

import argparse
import getpass
import http.client
import json
import os
import secrets
import ssl
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

API = "/api/v1"
OK = 200
CREATED = 201
NO_CONTENT = 204
UNAUTHORIZED = 401
FORBIDDEN = 403
NOT_FOUND = 404
TOO_MANY = 429
LOCK_FAILURES = 5
RATE_LIMIT = 20
PROXY_BURST = 40
# Both limits answer 429 RATE_LIMITED; only the message tells them apart (vps.md, Memory budget).
APP_LIMIT_MESSAGE = "Too many requests. Retry later."
PROXY_LIMIT_MESSAGE = "Too many requests at the proxy. Retry later."
IDLE_WAIT_S = 31 * 60
RATE_WINDOW_WAIT_S = 15 * 60
DEFAULT_STATE = Path.home() / ".ogk-vps-smoke.json"


@dataclass
class Response:
    status: int
    headers: Message
    raw: bytes

    def json(self) -> Any:
        try:
            return json.loads(self.raw or b"null")
        except ValueError:
            return None

    def _error(self, key: str) -> str | None:
        body = self.json()
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            value = body["error"].get(key)
            return None if value is None else str(value)
        return None

    @property
    def code(self) -> str | None:
        return self._error("code")

    @property
    def message(self) -> str | None:
        return self._error("message")

    @property
    def request_id(self) -> str | None:
        return self._error("request_id")

    def cookie(self, name: str) -> str | None:
        for header in self.headers.get_all("Set-Cookie") or []:
            key, _, rest = header.partition("=")
            if key.strip() == name:
                return rest.partition(";")[0]
        return None


@dataclass
class Report:
    part: str
    evidence: Path | None
    lines: list[str] = field(default_factory=list)
    failures: int = 0

    def say(self, text: str) -> None:
        print(text)
        self.lines.append(text)

    def check(self, label: str, ok: bool, detail: str = "") -> bool:
        if not ok:
            self.failures += 1
        self.say(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f"  ({detail})" if detail else ""))
        return ok

    def finish(self) -> int:
        outcome = f"{self.failures} FAILED" if self.failures else "all checks passed"
        self.say(f"{self.part}: {outcome}")
        if self.evidence is not None:
            with self.evidence.open("a", encoding="utf-8") as out:
                out.write("\n".join(self.lines) + "\n\n")
        return 1 if self.failures else 0


class Client:
    """All requests of one part go over ONE kept-alive HTTPS connection.

    A client behind a NAT with several outbound addresses may leave from a different address on
    every new connection, and the server then counts it as several clients (vps.md step 11).
    One connection keeps one source address. Reconnects are counted, and part3 fails if any
    happened, because its per-address count would no longer be meaningful.
    """

    def __init__(self, base: str) -> None:
        parts = urlsplit(base)
        if parts.scheme != "https" or not parts.hostname:
            raise SystemExit("--base must be an https:// URL")
        self.host = parts.hostname
        self.port = parts.port or 443
        self.context = ssl.create_default_context()
        self.connections = 0
        self._conn: http.client.HTTPSConnection | None = None

    @property
    def reconnects(self) -> int:
        return max(0, self.connections - 1)

    def _connection(self) -> http.client.HTTPSConnection:
        if self._conn is None:
            self._conn = http.client.HTTPSConnection(
                self.host, self.port, timeout=60, context=self.context
            )
            self.connections += 1
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def call(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        session: dict[str, str] | None = None,
        csrf: bool = True,
        headers: dict[str, str] | None = None,
    ) -> Response:
        data = None if body is None else json.dumps(body).encode()
        sent = {"Accept": "application/json"}
        if data is not None:
            sent["Content-Type"] = "application/json"
        if session is not None:
            sent["Cookie"] = f"ogk_session={session['token']}"
            if csrf:
                sent["X-CSRF-Token"] = session["csrf"]
        sent.update(headers or {})
        for attempt in (1, 2):
            conn = self._connection()
            try:
                conn.request(method, API + path, body=data, headers=sent)
                resp = conn.getresponse()
                raw = resp.read()
            except (http.client.RemoteDisconnected, ConnectionError, http.client.CannotSendRequest):
                # The server closed an idle connection: open a new one (counted) and retry once.
                self.close()
                if attempt == 2:  # noqa: PLR2004
                    raise
                continue
            if resp.getheader("Connection", "").lower() == "close":
                self.close()
            return Response(resp.status, resp.msg, raw)
        raise AssertionError("unreachable")

    def login(self, email: str, password: str, headers: dict[str, str] | None = None) -> Response:
        return self.call(
            "POST", "/auth/login", body={"email": email, "password": password}, headers=headers
        )


def session_of(response: Response) -> dict[str, str]:
    token = response.cookie("ogk_session")
    body = response.json()
    if response.status != OK or not token or not isinstance(body, dict):
        raise SystemExit(f"sign-in failed with {response.status} {response.code}")
    return {"token": token, "csrf": str(body["csrf_token"])}


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_password() -> str:
    return "Smoke-" + secrets.token_urlsafe(18)


def load_state(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise SystemExit(f"no state file at {path}: run part1 first")
    state: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return state


def save_state(path: Path, state: dict[str, Any]) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(state, out)


def wait_check(report: Report, since: float, seconds: int, what: str) -> bool:
    elapsed = time.time() - since
    return report.check(
        f"at least {seconds // 60} min since {what}",
        elapsed >= seconds,
        f"{elapsed / 60:.1f} min elapsed",
    )


def provision(client: Client, admin: dict[str, str], email: str) -> tuple[Response, str]:
    r = client.call(
        "POST", "/admin/parents", body={"email": email, "display_name": "Smoke"}, session=admin
    )
    body = r.json()
    temporary = str(body["temporary_password"]) if r.status == CREATED else ""
    return r, temporary


def activate(
    report: Report, client: Client, name: str, email: str, temporary: str
) -> tuple[dict[str, str], str]:
    """Temporary password -> 403 until changed -> 204 -> allowed."""
    first = session_of(client.login(email, temporary))
    gated = client.call("GET", "/children", session=first)
    report.check(
        f"{name}: before the password change, GET /children is 403 PASSWORD_CHANGE_REQUIRED",
        (gated.status, gated.code) == (FORBIDDEN, "PASSWORD_CHANGE_REQUIRED"),
        f"{gated.status} {gated.code}",
    )
    password = new_password()
    changed = client.call(
        "POST",
        "/auth/password",
        body={"current_password": temporary, "new_password": password},
        session=first,
    )
    report.check(
        f"{name}: password change is 204", changed.status == NO_CONTENT, str(changed.status)
    )
    allowed = client.call("GET", "/children", session=first)
    report.check(
        f"{name}: after the change, GET /children is 200", allowed.status == OK, str(allowed.status)
    )
    return first, password


def same_refusal(a: Response, b: Response) -> bool:
    def strip(r: Response) -> Any:
        body = r.json()
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            body["error"].pop("request_id", None)
        return body

    return (
        (a.status, strip(a)) == (b.status, strip(b))
        and "Retry-After" not in a.headers
        and ("Retry-After" not in b.headers)
    )


def part1(args: argparse.Namespace, report: Report) -> Client | None:
    client = Client(args.base)
    run = secrets.token_hex(4)
    report.say(f"part1  run {run}  started {now()}  base https://<host>")

    ready = client.call("GET", "/health/ready")
    report.check("health/ready is 200", ready.status == OK, str(ready.status))

    admin_password = getpass.getpass("Admin password (not echoed, not stored): ")
    admin = session_of(client.login(args.admin_email, admin_password))
    del admin_password
    report.check("admin signs in", True)

    report.say("Q1: accounts and household isolation")
    emails = {k: f"smoke-{k}-{run}@example.test" for k in ("a", "b", "c")}
    sessions: dict[str, dict[str, str]] = {}
    passwords: dict[str, str] = {}
    for key in ("a", "b"):
        r, temporary = provision(client, admin, emails[key])
        report.check(f"parent {key.upper()}: provisioned, 201", r.status == CREATED, str(r.status))
        sessions[key], passwords[key] = activate(
            report, client, f"parent {key.upper()}", emails[key], temporary
        )

    made = client.call(
        "POST",
        "/children",
        body={"display_name": "Smoke Kid", "age_band": "AGE_6_11", "time_zone": "UTC"},
        session=sessions["a"],
    )
    report.check("parent A creates a child, 201", made.status == CREATED, str(made.status))
    child_id = str(made.json()["id"])
    own = client.call("GET", "/children", session=sessions["a"])
    report.check("parent A lists the child", child_id in own.raw.decode())
    other = client.call("GET", "/children", session=sessions["b"])
    report.check(
        "parent B's list does not contain it",
        other.status == OK and child_id not in other.raw.decode(),
    )
    cross = client.call("GET", f"/children/{child_id}", session=sessions["b"])
    report.check(
        "parent B reading parent A's child gets 404 NOT_FOUND",
        (cross.status, cross.code) == (NOT_FOUND, "NOT_FOUND"),
        f"{cross.status} {cross.code}",
    )

    report.say("CSRF")
    forged = client.call(
        "POST",
        "/children",
        body={"display_name": "No Token", "age_band": "UNDER_6", "time_zone": "UTC"},
        session=sessions["a"],
        csrf=False,
    )
    report.check(
        "a write without X-CSRF-Token is 403 CSRF_FAILED",
        (forged.status, forged.code) == (FORBIDDEN, "CSRF_FAILED"),
        f"{forged.status} {forged.code}",
    )
    after = client.call("GET", "/children", session=sessions["a"]).json()
    report.check("nothing was created", isinstance(after, dict) and len(after["items"]) == 1)

    report.say("Q2: lockout")
    r, temporary_c = provision(client, admin, emails["c"])
    report.check("parent C: provisioned, 201", r.status == CREATED, str(r.status))
    for n in range(1, LOCK_FAILURES + 1):
        wrong = client.login(emails["c"], "Not-The-Password-1")
        report.check(
            f"wrong password {n}/{LOCK_FAILURES} is 401 INVALID_CREDENTIALS",
            (wrong.status, wrong.code) == (UNAUTHORIZED, "INVALID_CREDENTIALS"),
            f"{wrong.status} {wrong.code}",
        )
    locked = client.login(emails["c"], temporary_c)
    unknown = client.login(f"smoke-nobody-{run}@example.test", "Not-The-Password-1")
    report.check(
        "the correct password on the locked account is 401 INVALID_CREDENTIALS",
        (locked.status, locked.code) == (UNAUTHORIZED, "INVALID_CREDENTIALS"),
        f"{locked.status} {locked.code}",
    )
    report.check(
        "the locked answer equals the unknown-e-mail answer, with no Retry-After",
        same_refusal(locked, unknown),
    )
    client.call("POST", "/auth/logout", session=sessions["a"])
    client.call("POST", "/auth/logout", session=admin)

    report.say(f"Idle: parent B's session is left untouched from {now()}")
    save_state(
        args.state,
        {
            "run": run,
            "base": args.base,
            "email_c": emails["c"],
            "temporary_c": temporary_c,
            "idle_session": sessions["b"],
            "part1_at": time.time(),
        },
    )
    report.say(f"Next: part2 no earlier than {IDLE_WAIT_S // 60} min from now")
    return client


def part2(args: argparse.Namespace, report: Report) -> Client | None:
    state = load_state(args.state)
    client = Client(state["base"])
    report.say(f"part2  run {state['run']}  started {now()}")
    if not wait_check(report, state["part1_at"], IDLE_WAIT_S, "part1"):
        return None

    first = client.call("GET", "/auth/session", session=state["idle_session"])
    report.check(
        "the idle session is 401 SESSION_EXPIRED",
        (first.status, first.code) == (UNAUTHORIZED, "SESSION_EXPIRED"),
        f"{first.status} {first.code}",
    )
    second = client.call("GET", "/auth/session", session=state["idle_session"])
    report.check(
        "after that it is 401 UNAUTHENTICATED",
        (second.status, second.code) == (UNAUTHORIZED, "UNAUTHENTICATED"),
        f"{second.status} {second.code}",
    )

    report.say("Q2: after the 15-minute lock")
    ended = client.login(state["email_c"], state["temporary_c"])
    report.check("parent C signs in again, 200", ended.status == OK, str(ended.status))
    for n in range(1, LOCK_FAILURES):
        client.login(state["email_c"], "Not-The-Password-1")
        report.say(f"  wrong password {n}/{LOCK_FAILURES - 1}")
    still = client.login(state["email_c"], state["temporary_c"])
    report.check(
        "4 new failures do not lock (the counter was reset), 200",
        still.status == OK,
        str(still.status),
    )
    state["part2_at"] = time.time()
    save_state(args.state, state)
    report.say(f"Next: part3 no earlier than {RATE_WINDOW_WAIT_S // 60} min from now")
    return client


def part3(args: argparse.Namespace, report: Report) -> Client | None:
    state = load_state(args.state)
    client = Client(state["base"])
    started = now()
    report.say(f"part3  run {state['run']}  started {started}")
    if "part2_at" not in state or not wait_check(
        report, state["part2_at"], RATE_WINDOW_WAIT_S, "part2"
    ):
        return None
    report.say(
        "client-ip.md step 5: 20 attempts, each with a different forged X-Forwarded-For "
        "(192.0.2.0/24, RFC 5737). nginx overwrites the header, so the app must count them "
        "all against this machine."
    )
    nobody = f"smoke-nobody-{state['run']}@example.test"
    statuses = []
    for n in range(1, RATE_LIMIT + 1):
        r = client.login(nobody, "Not-The-Password-1", headers={"X-Forwarded-For": f"192.0.2.{n}"})
        statuses.append(r.status)
    report.check(
        f"attempts 1-{RATE_LIMIT} are 401",
        all(s == UNAUTHORIZED for s in statuses),
        ",".join(map(str, sorted(set(statuses)))),
    )
    last = client.login(nobody, "Not-The-Password-1", headers={"X-Forwarded-For": "192.0.2.99"})
    report.check(
        f"attempt {RATE_LIMIT + 1}, with yet another forged address, is the app's 429 RATE_LIMITED",
        (last.status, last.code, last.message) == (TOO_MANY, "RATE_LIMITED", APP_LIMIT_MESSAGE),
        f"{last.status} {last.code}, {'app' if last.message == APP_LIMIT_MESSAGE else 'other'}",
    )

    report.say(
        f"Proxy limit: {PROXY_BURST} rapid attempts trip nginx's per-address rate "
        "(30 a minute, burst 30)"
    )
    answers = [client.login(nobody, "Not-The-Password-1") for _ in range(PROXY_BURST)]
    proxy = [r for r in answers if r.message == PROXY_LIMIT_MESSAGE]
    report.check(
        "every answer is 429 RATE_LIMITED, none is 503",
        all((r.status, r.code) == (TOO_MANY, "RATE_LIMITED") for r in answers),
        ",".join(sorted({f"{r.status} {r.code}" for r in answers})),
    )
    report.check(
        "nginx answered some of them itself, with its own message",
        bool(proxy),
        f"{len(proxy)} from nginx, {len(answers) - len(proxy)} from the app",
    )
    report.check(
        "nginx's answers carry Retry-After and a request_id equal to X-Request-ID",
        bool(proxy)
        and all(
            r.headers.get("Retry-After")
            and r.request_id
            and r.request_id == r.headers.get("X-Request-ID")
            for r in proxy
        ),
    )
    report.say(
        "Next: on the server, the census for this run (vps.md step 11; it must find no "
        f"forged address): --since {started}. Then second-client within 15 min."
    )
    return client


def second_client(args: argparse.Namespace, report: Report) -> Client | None:
    client = Client(args.base)
    report.say(f"second-client  started {now()}  (a different public address)")
    r = client.login(
        f"smoke-nobody-second-{secrets.token_hex(4)}@example.test", "Not-The-Password-1"
    )
    report.check(
        "one attempt is 401 INVALID_CREDENTIALS, not 429: clients are told apart",
        (r.status, r.code) == (UNAUTHORIZED, "INVALID_CREDENTIALS"),
        f"{r.status} {r.code}",
    )
    return client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("part", choices=["part1", "part2", "part3", "second-client"])
    parser.add_argument("--base", help="https://<host> (part1 and second-client)")
    parser.add_argument("--admin-email", help="the administrator's e-mail (part1)")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--evidence", type=Path, help="append the report to this file")
    args = parser.parse_args(argv)
    if args.part in ("part1", "second-client") and not args.base:
        parser.error("--base is required")
    if args.part == "part1" and not args.admin_email:
        parser.error("--admin-email is required")
    report = Report(args.part, args.evidence)
    run = {"part1": part1, "part2": part2, "part3": part3, "second-client": second_client}
    client = run[args.part](args, report)
    if client is not None:
        client.close()
        used = f"{client.connections} connection(s), {client.reconnects} reconnect(s)"
        if args.part == "part3":
            # The per-address count is only meaningful if every attempt left from one address.
            report.check(
                "every request used one connection, so one source address",
                client.reconnects == 0,
                used,
            )
        else:
            report.say(f"  connections: {used}")
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
