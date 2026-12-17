"""Shared set-up for the child-request API tests: a household, an enrolled agent, its child view."""

from __future__ import annotations

import datetime as dt
import sqlite3
import uuid

from tests.api.devices.conftest import admin, db, home, neighbour

__all__ = ["admin", "db", "home", "insert_request", "neighbour"]

ISO = "%Y-%m-%dT%H:%M:%S.%fZ"


def insert_request(
    db: sqlite3.Connection,
    *,
    child_id: str,
    device_id: str,
    created_at: dt.datetime,
    kind: str = "ADDITIONAL_TIME",
    domain: str | None = None,
    status: str = "PENDING",
) -> str:
    """A request row written directly (an old request the clock cannot reach through the API)."""
    (parent_id,) = db.execute("SELECT parent_id FROM children WHERE id = ?", (child_id,)).fetchone()
    request_id = str(uuid.uuid4())
    decided = None if status == "PENDING" else created_at.strftime(ISO)
    db.execute(
        "INSERT INTO child_requests (id, parent_id, child_id, device_id, type, domain, status,"
        " created_at, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (request_id, parent_id, child_id, device_id, kind, domain, status,
         created_at.strftime(ISO), decided),
    )  # fmt: skip
    db.commit()
    return request_id
