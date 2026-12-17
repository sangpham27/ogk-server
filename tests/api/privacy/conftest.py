"""Shared set-up for the privacy API tests: a household with a child (and its devices)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from tests._support.accounts import API, Session
from tests.api.devices.conftest import admin, db, home, neighbour

__all__ = ["admin", "db", "home", "neighbour"]


def request_deletion(
    client: TestClient,
    session: Session,
    child_id: str,
    body: dict[str, Any] | None = None,
    *,
    key: str | None = None,
    csrf: bool = True,
) -> Any:
    headers = session.headers(csrf=csrf)
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(
        f"{API}/children/{child_id}/activity-deletions",
        json={} if body is None else body,
        headers=headers,
    )


def list_deletions(client: TestClient, session: Session, child_id: str, **params: Any) -> Any:
    return client.get(
        f"{API}/children/{child_id}/activity-deletions", params=params, headers=session.headers()
    )


def read_deletion(client: TestClient, session: Session, deletion_id: str) -> Any:
    return client.get(f"{API}/activity-deletions/{deletion_id}", headers=session.headers())


def journal_lines(app: Any) -> list[dict[str, Any]]:
    path: Path = app.state.container.settings.data_dir / "journal" / "deletions.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def count(db: sqlite3.Connection, table: str) -> int:
    return int(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])  # noqa: S608
