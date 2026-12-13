"""Shared set-up for the command integration tests: an enrolled device and direct calls to the
commands use cases (the routes are tested in tests/api/commands)."""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.value_objects import ParentScope
from tests.api.devices.conftest import Household, admin, db, home, neighbour

__all__ = ["admin", "db", "home", "neighbour"]

ADDRESS = "192.0.2.10"


def parent_audit(home: Household) -> AuditContext:
    return AuditContext(actor_user_id=home.session.user_id, actor_role="PARENT", source_ip=ADDRESS)


def issue_direct(
    app: Any,
    home: Household,
    device_id: str,
    kind: str = "LOCK",
    *,
    key: str | None = None,
) -> Any:
    services = app.state.container.business.commands
    return services.issue.execute(
        ParentScope(home.session.user_id),
        parent_audit(home),
        uuid.UUID(device_id),
        kind,
        idempotency_key=key,
        request_hash=b"\x01" * 32,
    )


def command_row(db: sqlite3.Connection, command_id: object) -> sqlite3.Row:
    db.row_factory = sqlite3.Row
    row: sqlite3.Row = db.execute(
        "SELECT * FROM remote_commands WHERE id = ?", (str(command_id),)
    ).fetchone()
    return row


def command_seq(db: sqlite3.Connection, device_id: str) -> int:
    row = db.execute("SELECT command_seq FROM devices WHERE id = ?", (device_id,)).fetchone()
    return int(row[0])
