"""Shared set-up for the policy API tests: a household with a child, and policy helpers.

Every child starts with its default policy at version 1 (R-41), created by ``CreateChild``.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests._support.accounts import API
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    admin,
    db,
    enroll_new,
    home,
    neighbour,
)

__all__ = ["admin", "db", "home", "neighbour"]

CATEGORIES = (
    "EDUCATION",
    "ENTERTAINMENT",
    "SOCIAL_NETWORKING",
    "GAMING",
    "AGE_INAPPROPRIATE",
    "UNCLASSIFIED",
)
DAY = "0" * 12 + "1" * 32 + "0" * 4  # default profile: 22:00 - 06:00 restricted (R-41)
DEFAULT_CONTENT: dict[str, Any] = {
    "weekday_quota_min": 120,
    "weekend_quota_min": 180,
    "schedule_slots": DAY * 7,
    "safesearch_enabled": True,
    "categories": {c: "BLOCK" if c == "AGE_INAPPROPRIATE" else "ALLOW" for c in CATEGORIES},
    "applications": [],
    "domains": [],
}


def content(**changes: Any) -> dict[str, Any]:
    return {**DEFAULT_CONTENT, **changes}


def domain_rule(domain: str, *, subdomains: bool = False) -> dict[str, Any]:
    return {"action": "BLOCK", "domain": domain, "include_subdomains": subdomains, "reason": "R"}


# ----------------------------------------------------------------------------- parent routes
def child_policy(client: TestClient, household: Household, child_id: str | None = None) -> Any:
    return client.get(
        f"{API}/children/{child_id or household.child_id}/policy",
        headers=household.session.headers(),
    )


def publish(
    client: TestClient,
    household: Household,
    expected: int,
    body: dict[str, Any],
    *,
    child_id: str | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    return client.post(
        f"{API}/children/{child_id or household.child_id}/policy/versions",
        json={"expected_version": expected, "content": body},
        headers=household.session.headers() if headers is None else headers,
    )


def versions(client: TestClient, household: Household, **params: Any) -> Any:
    return client.get(
        f"{API}/children/{household.child_id}/policy/versions",
        params=params,
        headers=household.session.headers(),
    )


def version(client: TestClient, household: Household, number: int) -> Any:
    return client.get(
        f"{API}/children/{household.child_id}/policy/versions/{number}",
        headers=household.session.headers(),
    )


def publish_override(
    client: TestClient, household: Household, device_id: str, expected: int, body: dict[str, Any]
) -> Any:
    return client.post(
        f"{API}/devices/{device_id}/policy/versions",
        json={"expected_version": expected, "content": body},
        headers=household.session.headers(),
    )


def remove_override(client: TestClient, household: Household, device_id: str) -> Any:
    return client.delete(f"{API}/devices/{device_id}/policy", headers=household.session.headers())


def device_policy(client: TestClient, household: Household, device_id: str) -> Any:
    return client.get(f"{API}/devices/{device_id}/policy", headers=household.session.headers())


# ----------------------------------------------------------------------------- other callers
def no_address_client(app: Any) -> TestClient:
    """A client whose requests carry no peer address, so no client IP resolves (R-14)."""

    async def no_peer(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            scope = {**scope, "client": None}
        await app(scope, receive, send)

    return TestClient(no_peer, base_url="https://testserver", raise_server_exceptions=False)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def child_view_headers(client: TestClient, device: EnrolledDevice) -> dict[str, str]:
    issued = client.post(f"{API}/device/child-view-tokens", headers=bearer(device.access_token))
    assert issued.status_code == 201, issued.text
    return bearer(issued.json()["token"])


def enrolled(client: TestClient, household: Household) -> EnrolledDevice:
    return enroll_new(client, household, fingerprint=f"fp-{uuid.uuid4().hex}")


# ----------------------------------------------------------------------------- stored rows
def count(db: sqlite3.Connection, table: str) -> int:
    value: int = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
    return value


def policy_audit(db: sqlite3.Connection, child_id: str) -> list[sqlite3.Row]:
    db.row_factory = sqlite3.Row
    return db.execute(
        "SELECT * FROM policy_audit_records WHERE child_id = ? ORDER BY seq", (child_id,)
    ).fetchall()


def revision(db: sqlite3.Connection, device_id: str) -> int | None:
    row = db.execute(
        "SELECT effective_revision FROM device_policy_state WHERE device_id = ?", (device_id,)
    ).fetchone()
    return None if row is None else int(row[0])


def revisions(db: sqlite3.Connection) -> dict[str, int]:
    rows = db.execute("SELECT device_id, effective_revision FROM device_policy_state")
    return {str(device_id): int(rev) for device_id, rev in rows}


def error_code(response: Any) -> str:
    code: str = response.json()["error"]["code"]
    return code
