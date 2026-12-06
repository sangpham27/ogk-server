"""Shared set-up for the device API tests: a signed-in parent with one child."""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import (
    API,
    Session,
    active_parent,
    bootstrap_admin,
    create_child,
    sign_in,
)

CONSENT = {"consent_acknowledged": True, "consent_text_version": "v1"}  # OGK_CONSENT_TEXT_VERSION


@dataclass(frozen=True)
class Household:
    session: Session
    child_id: str


def new_household(app: Any, client: TestClient, admin: Session, email: str) -> Household:
    account = active_parent(app, client, admin, email)
    session = sign_in(app, account.email, account.password)
    created = create_child(client, session)
    assert created.status_code == 201, created.text
    return Household(session, created.json()["id"])


@pytest.fixture
def admin(business_app: Any) -> Session:
    account = bootstrap_admin(business_app)
    return sign_in(business_app, account.email, account.password)


@pytest.fixture
def home(business_app: Any, bclient: TestClient, admin: Session) -> Household:
    return new_household(business_app, bclient, admin, "parent@example.test")


@pytest.fixture
def neighbour(business_app: Any, bclient: TestClient, admin: Session) -> Household:
    return new_household(business_app, bclient, admin, "neighbour@example.test")


def request_code(
    client: TestClient,
    session: Session,
    child_id: str,
    body: dict[str, Any] | None = None,
    *,
    csrf: bool = True,
) -> Any:
    return client.post(
        f"{API}/children/{child_id}/enrollment-codes",
        json=CONSENT if body is None else body,
        headers=session.headers(csrf=csrf),
    )


@pytest.fixture
def db(migrated_db: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(migrated_db, isolation_level=None)
    try:
        yield connection
    finally:
        connection.close()


def code_rows(db: sqlite3.Connection, parent_id: uuid.UUID | None = None) -> list[sqlite3.Row]:
    db.row_factory = sqlite3.Row
    sql = "SELECT * FROM enrollment_codes"
    if parent_id is None:
        return db.execute(sql + " ORDER BY created_at, id").fetchall()
    return db.execute(
        sql + " WHERE parent_id = ? ORDER BY created_at, id", (str(parent_id),)
    ).fetchall()


FINGERPRINT = "fp-0123456789abcdef-study-pc"


def enroll(
    client: TestClient,
    code: str,
    *,
    fingerprint: str = FINGERPRINT,
    name: str = "Study PC",
    **extra: Any,
) -> Any:
    body = {
        "pairing_code": code,
        "device_fingerprint": fingerprint,
        "device_name": name,
        "agent_version": "1.0.0",
        "os_version": "Windows 11 23H2",
        **extra,
    }
    return client.post(f"{API}/device/enrollments", json=body)


def new_code(client: TestClient, household: Household) -> str:
    response = request_code(client, household.session, household.child_id)
    assert response.status_code == 201, response.text
    code: str = response.json()["code"]
    return code


def device_rows(db: sqlite3.Connection) -> list[sqlite3.Row]:
    db.row_factory = sqlite3.Row
    return db.execute("SELECT * FROM devices ORDER BY enrolled_at, id").fetchall()


@dataclass(frozen=True)
class EnrolledDevice:
    device_id: str
    access_token: str
    refresh_token: str


def enroll_new(
    client: TestClient, household: Household, *, fingerprint: str = FINGERPRINT
) -> EnrolledDevice:
    response = enroll(client, new_code(client, household), fingerprint=fingerprint)
    assert response.status_code == 201, response.text
    body = response.json()
    return EnrolledDevice(body["device_id"], body["access_token"], body["refresh_token"])


def refresh(
    client: TestClient,
    device: EnrolledDevice,
    *,
    token: str | None = None,
    fingerprint: str = FINGERPRINT,
    key: str | None = None,
    device_id: str | None = None,
) -> Any:
    """``POST /device/tokens/refresh`` with ``device``'s refresh token unless ``token`` is given."""
    body = {
        "device_id": device.device_id if device_id is None else device_id,
        "refresh_token": device.refresh_token if token is None else token,
        "device_fingerprint": fingerprint,
    }
    headers = {} if key is None else {"Idempotency-Key": key}
    return client.post(f"{API}/device/tokens/refresh", json=body, headers=headers)


def rotated(device: EnrolledDevice, response: Any) -> EnrolledDevice:
    """The device's credentials after a successful refresh."""
    assert response.status_code == 200, response.text
    body = response.json()
    return EnrolledDevice(device.device_id, body["access_token"], body["refresh_token"])


def credential_rows(db: sqlite3.Connection, device_id: str) -> list[sqlite3.Row]:
    db.row_factory = sqlite3.Row
    return db.execute(
        "SELECT * FROM device_credentials WHERE device_id = ? ORDER BY expires_at, id", (device_id,)
    ).fetchall()


def security_events(db: sqlite3.Connection, event_type: str) -> list[sqlite3.Row]:
    db.row_factory = sqlite3.Row
    return db.execute(
        "SELECT * FROM security_events WHERE type = ? ORDER BY occurred_at, id", (event_type,)
    ).fetchall()


def device_status(db: sqlite3.Connection, device_id: str) -> str:
    return str(db.execute("SELECT status FROM devices WHERE id = ?", (device_id,)).fetchone()[0])


def get_device(client: TestClient, household: Household, device_id: str) -> Any:
    return client.get(f"{API}/devices/{device_id}", headers=household.session.headers())


def rename(
    client: TestClient, household: Household, device_id: str, name: str, version: int
) -> Any:
    return client.patch(
        f"{API}/devices/{device_id}",
        json={"name": name, "version": version},
        headers=household.session.headers(),
    )


def revoke(client: TestClient, household: Household, device_id: str) -> Any:
    return client.post(f"{API}/devices/{device_id}/revoke", headers=household.session.headers())


def remove(client: TestClient, household: Household, device_id: str) -> Any:
    return client.delete(f"{API}/devices/{device_id}", headers=household.session.headers())


def audit_entries(db: sqlite3.Connection, action: str) -> list[sqlite3.Row]:
    db.row_factory = sqlite3.Row
    return db.execute(
        "SELECT * FROM household_audit_records WHERE action = ? ORDER BY seq", (action,)
    ).fetchall()


def list_devices(
    client: TestClient,
    household: Household,
    *,
    child_id: str | None = None,
    status: str | None = None,
) -> Any:
    params = {} if status is None else {"status": status}
    return client.get(
        f"{API}/children/{household.child_id if child_id is None else child_id}/devices",
        params=params,
        headers=household.session.headers(),
    )
