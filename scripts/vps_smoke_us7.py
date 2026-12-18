"""US7 smoke test against a VPS deployment (docs/deployment/vps.md, step 11; task T405).

Run from the repository root; it drives the simulated agent in ``tests/agent_sim`` over HTTP:

    PYTHONPATH=. python scripts/vps_smoke_us7.py --base https://<host> \
        --admin-email <admin-email> --evidence docs/evidence/vps-us7.txt

Synthetic data only: it creates one parent ``smoke-us7-<run>@example.test`` with two children.
The operator types the admin password at its prompt; the password is never echoed or stored.

1. The administrator signs in and provisions the test parent, who sets a password and creates
   two children; one simulated agent enrolls for each child.
2. The parent publishes version 2 of the first child's policy and sets an override on its
   device.
3. The parent's history of the first child (``GET /children/{id}/policy-history``) and the
   child view's (``GET /child-view/policy-history``) are equal, newest first; every parent
   change carries a source address, the same one (it is compared, never printed); walking one
   record per page gives the same history.
4. The device filter returns the override's records only; the other child's device is 404.
5. The parent revokes the device; its records are still filtered (200). The parent revokes and
   removes every smoke device.

Exactly one HTTP connection (kept alive; the run fails if it had to reconnect). It prints
PASS/FAIL lines with counts only, without tokens, passwords, codes, ids, e-mail addresses,
source addresses or the host (shown as ``<host>``), and appends them to ``--evidence`` when
given. It ends with a reminder of the checks only the project owner can run on the VPS.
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
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.state import StateStore

from scripts.smoke_devices import SmokeDevices, cleans_up
from scripts.vps_smoke_us2 import API, CREATED, NO_CONTENT, OK, Abort, Account, Report, got
from scripts.vps_smoke_us3 import CONSENT_VERSION, TIME_ZONE, content

NOT_FOUND = 404
PAGE_LIMIT = 100
MAX_PAGES = 50
REMINDER = (
    "  on the VPS (project owner, read-only): count the DEVICE_REVOKED and DEVICE_REMOVED"
    " security events (numbers only); record MemoryCurrent / MemoryPeak and the database size"
)


class Report7(Report):
    def finish(self) -> int:
        self.say(
            f"us7 smoke: {f'{self.failures} FAILED' if self.failures else 'all checks passed'}"
        )
        if self.evidence is not None:
            with self.evidence.open("a", encoding="utf-8") as out:
                out.write("\n".join(self.lines) + "\n\n")
        return 1 if self.failures else 0


def pages(fetch: Callable[[dict[str, Any]], Any], limit: int) -> list[dict[str, Any]] | None:
    """Every record over the cursor pages; None if a page is not 200 or there are too many."""
    items: list[dict[str, Any]] = []
    params: dict[str, Any] = {"limit": limit}
    for _ in range(MAX_PAGES):
        r = fetch(params)
        if r.status_code != OK:
            return None
        body = r.json()
        items.extend(body.get("items", []))
        cursor = body.get("next_cursor")
        if cursor is None:
            return items
        params = {"limit": limit, "cursor": cursor}
    return None


def read(parent: Account, path: str, params: dict[str, Any]) -> Any:
    """A GET with query parameters in the parent's session (``Account.call`` sends none)."""
    headers = {"Cookie": f"ogk_session={parent.token}"}
    return parent.client.get(f"{API}{path}", params=params, headers=headers)


def parent_history(
    parent: Account, child_id: str, limit: int = PAGE_LIMIT, device_id: str | None = None
) -> list[dict[str, Any]] | None:
    extra = {} if device_id is None else {"device_id": device_id}
    return pages(
        lambda p: read(parent, f"/children/{child_id}/policy-history", {**p, **extra}),
        limit,
    )


def child_history(client: Any, tray: dict[str, str]) -> list[dict[str, Any]] | None:
    return pages(
        lambda p: client.get(f"{API}/child-view/policy-history", params=p, headers=tray),
        PAGE_LIMIT,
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
    today: Callable[[], dt.date] | None = None,
    connections: Callable[[], int | None] = lambda: None,
) -> None:
    run_id = secrets.token_hex(4)
    started = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    report.say(f"us7 smoke  run {run_id}  started {started}  base https://<host>")

    def need(label: str, ok: bool, detail: str = "") -> None:
        if not report.check(label, ok, detail):
            raise Abort(label)

    admin = Account(client)
    r = admin.login(admin_email, admin_password)
    need("the administrator signs in", r.status_code == OK, got(r))
    r = admin.call("GET", "/auth/session")
    need("GET /auth/session is 200", r.status_code == OK, got(r))
    admin.csrf = str(r.json()["csrf_token"])
    email = f"smoke-us7-{run_id}@example.test"
    r = admin.call("POST", "/admin/parents", json={"email": email, "display_name": "Smoke US7"})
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
    agents: list[SimulatedAgent] = []
    devices: list[str] = []
    for index, name in enumerate(("Smoke Kid", "Smoke Sibling")):
        r = parent.call(
            "POST",
            "/children",
            json={"display_name": name, "age_band": "AGE_6_11", "time_zone": TIME_ZONE},
        )
        need(f"parent creates child {index + 1} (201)", r.status_code == CREATED, got(r))
        children.append(str(r.json()["id"]))
        r = parent.call(
            "POST",
            f"/children/{children[-1]}/enrollment-codes",
            json={"consent_acknowledged": True, "consent_text_version": CONSENT_VERSION},
        )
        need(f"a pairing code for child {index + 1} (201)", r.status_code == CREATED, got(r))
        agent = SimulatedAgent(
            HttpTransport(client),
            StateStore(state_dir / f"agent-{index}.json"),
            Computer(f"fp-smoke-us7-{run_id}-{index}", name=f"Smoke PC {index + 1}"),
            today=today or (lambda: dt.datetime.now(ZoneInfo(TIME_ZONE)).date()),
        )
        devices.append(fleet.track(agent.enroll(str(r.json()["code"]))))
        agents.append(agent)
    report.check("two agents enroll, one per child", len(set(devices)) == 2)  # noqa: PLR2004
    child_id, device_id, sibling_device = children[0], devices[0], devices[1]

    published = parent.call(
        "POST",
        f"/children/{child_id}/policy/versions",
        json={"expected_version": 1, "content": content(90)},
    )
    override = parent.call(
        "POST",
        f"/devices/{device_id}/policy/versions",
        json={"expected_version": 0, "content": content(45)},
    )
    need(
        "the parent publishes version 2 and sets an override (201, 201)",
        (published.status_code, override.status_code) == (CREATED, CREATED),
        f"{got(published)}, {got(override)}",
    )

    history = parent_history(parent, child_id) or []
    tray = {"Authorization": f"Bearer {agents[0].child_view_token()}"}
    seen = child_history(client, tray)
    report.check(
        "the parent's and the child's histories are equal, newest first",
        bool(history)
        and seen == history
        and [i["occurred_at"] for i in history]
        == sorted((i["occurred_at"] for i in history), reverse=True),
        f"{len(history)} and {len(seen or [])} records",
    )
    changes = [i for i in history if i.get("actor_role") == "PARENT"]
    addresses = {i.get("source_ip") for i in changes}
    report.check(
        "every parent change has a source address, the same one",
        len(changes) >= 2 and len(addresses) == 1 and None not in addresses,  # noqa: PLR2004
        f"{len(changes)} parent changes, {len(addresses)} distinct address(es)",
    )
    report.check(
        "every SYSTEM record has none",
        all(i.get("source_ip") is None for i in history if i.get("actor_role") == "SYSTEM"),
    )
    report.check(
        "one record per page walks the same history",
        parent_history(parent, child_id, limit=1) == history,
    )
    filtered = parent_history(parent, child_id, device_id=device_id)
    report.check(
        "the device filter returns the override's records only",
        bool(filtered)
        and all(i.get("device_id") == device_id for i in filtered or [])
        and [i.get("action") for i in filtered or []] == ["OVERRIDE_CREATED"],
        f"{len(filtered or [])} record(s)",
    )
    r = read(parent, f"/children/{child_id}/policy-history", {"device_id": sibling_device})
    report.check("another child's device is 404", r.status_code == NOT_FOUND, got(r))

    r = fleet.revoke(device_id)
    report.check("the parent revokes the device (200)", r.status_code == OK, got(r))
    r = read(parent, f"/children/{child_id}/policy-history", {"device_id": device_id})
    report.check(
        "the revoked device's records are still filtered (200)", r.status_code == OK, got(r)
    )

    cleaned = fleet.revoke(sibling_device).status_code == OK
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

    report = Report7(args.evidence)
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
        tempfile.TemporaryDirectory(prefix="ogk-us7-smoke-") as tmp,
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
