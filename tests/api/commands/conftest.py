"""Shared set-up for the command API tests: a household with a child and an enrolled device."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests._support.accounts import API, Session
from tests.api.devices.conftest import admin, db, home, neighbour

__all__ = ["admin", "db", "home", "neighbour"]


def issue(
    client: TestClient,
    session: Session,
    device_id: str,
    kind: str = "LOCK",
    *,
    key: str | None = None,
    body: dict[str, Any] | None = None,
    csrf: bool = True,
) -> Any:
    headers = session.headers(csrf=csrf)
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(
        f"{API}/devices/{device_id}/commands",
        json={"type": kind} if body is None else body,
        headers=headers,
    )


def listing(client: TestClient, session: Session, device_id: str, **params: Any) -> Any:
    return client.get(
        f"{API}/devices/{device_id}/commands", params=params, headers=session.headers()
    )


def read(client: TestClient, session: Session, command_id: str) -> Any:
    return client.get(f"{API}/commands/{command_id}", headers=session.headers())
