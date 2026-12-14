"""No secret reaches a security event or the log (task T397; SC-032; FR-124, FR-076; research
R-86; Constitution XII). Lock-in: passes at once, no red evidence.

Every security-event writer is driven with sentinel values: a wrong password, an unknown e-mail,
a forged refresh token, a session cookie and a CSRF token, a reused refresh token, a late command
result, a revoke and a removal. Every ``security_events`` row is then read whole, its source
address decrypted, together with every captured log record: no sentinel, no password, no token,
no cookie and no unknown e-mail appears in either. The unknown e-mail's failure has no user and
a reason code only. The pattern is tests/unit/platform/test_log_privacy.py's.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.audit.infrastructure.store import SECURITY_IP_AAD
from ogk.platform.clock import FakeClock
from ogk.platform.logging import JsonFormatter
from tests._support.accounts import API, active_parent, login_http
from tests.api.commands.conftest import issue
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    enroll_new,
    refresh,
    remove,
    revoke,
    rotated,
)

pytestmark = [pytest.mark.privacy, pytest.mark.req("SC-032", "FR-077", "FR-124", "FR-076")]

MARK = uuid.uuid4().hex
PASSWORD = f"sentinel-pw-{MARK}"
UNKNOWN = f"sentinel-{MARK}@example.test"
FORGED_REFRESH = f"sentinel-refresh-{MARK}"
COOKIE = f"sentinel-cookie-{MARK}"
CSRF = f"sentinel-csrf-{MARK}"
SENTINELS = (PASSWORD, UNKNOWN, FORGED_REFRESH, COOKIE, CSRF, MARK)


class Captured(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    @property
    def text(self) -> str:
        return "\n".join(JsonFormatter().format(r) for r in self.records)


@pytest.fixture
def captured() -> Iterator[Captured]:
    handler = Captured()
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def fingerprint() -> str:
    return f"fp-{uuid.uuid4().hex}"


def every_event(app: Any, db: sqlite3.Connection) -> list[dict[str, Any]]:
    cipher = app.state.container.business.cipher
    db.row_factory = sqlite3.Row
    rows = []
    for row in db.execute("SELECT * FROM security_events ORDER BY occurred_at, id"):
        event = dict(row)
        encrypted = event.pop("source_ip_enc")
        event["source_ip"] = (
            None if encrypted is None else cipher.decrypt_str(encrypted, aad=SECURITY_IP_AAD)
        )
        rows.append(event)
    return rows


def test_no_secret_reaches_a_security_event_or_the_log(  # noqa: PLR0917
    business_app: Any,
    bclient: TestClient,
    admin: Any,
    home: Household,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    captured: Captured,
) -> None:
    owner = active_parent(business_app, bclient, admin, f"owner-{MARK[:8]}@example.test")
    secrets: list[str] = []

    # sign-in: a wrong password, an unknown e-mail
    assert login_http(bclient, owner.email, PASSWORD).status_code == 401
    assert login_http(bclient, UNKNOWN, PASSWORD).status_code == 401

    # a session cookie and a CSRF token that are not valid
    bclient.cookies.clear()
    forged = bclient.post(
        f"{API}/auth/logout", headers={"Cookie": f"ogk_session={COOKIE}", "X-CSRF-Token": CSRF}
    )
    assert forged.status_code == 401

    # a forged refresh token, then a reused one
    fp = fingerprint()
    device: EnrolledDevice = enroll_new(bclient, home, fingerprint=fp)
    assert refresh(bclient, device, token=FORGED_REFRESH, fingerprint=fp).status_code == 401
    secrets += [device.access_token, device.refresh_token]
    fresh = rotated(device, refresh(bclient, device, fingerprint=fp))
    secrets += [fresh.access_token, fresh.refresh_token]
    assert refresh(bclient, device, fingerprint=fp).status_code == 401  # reuse: revoked

    # a late command result
    late_device = enroll_new(bclient, home, fingerprint=fingerprint())
    secrets += [late_device.access_token, late_device.refresh_token]
    lock = issue(bclient, home.session, late_device.device_id, "LOCK").json()["id"]
    fake_clock.advance(minutes=10)
    late = bclient.post(
        f"{API}/device/commands/{lock}/results",
        json={"outcome": "EXECUTED", "executed_at": fake_clock.now().isoformat()},
        headers={"Authorization": f"Bearer {late_device.access_token}"},
    )
    assert late.status_code == 200, late.text

    # a revoke and a removal
    assert revoke(bclient, home, late_device.device_id).status_code == 200
    removed = enroll_new(bclient, home, fingerprint=fingerprint())
    secrets += [removed.access_token, removed.refresh_token]
    assert remove(bclient, home, removed.device_id).status_code == 204
    secrets += [home.session.token, home.session.csrf_token]

    events = every_event(business_app, db)
    types = {e["type"] for e in events}
    expected = {
        "LOGIN_FAILED",
        "DEVICE_REFRESH_REUSE",
        "LATE_COMMAND_RESULT",
        "DEVICE_REVOKED",
        "DEVICE_REMOVED",
    }
    assert expected <= types, types

    stored = json.dumps(events, default=str)
    logged = captured.text
    assert captured.records  # the log was captured: the check below is not vacuous
    for value in (*SENTINELS, *secrets):
        assert value not in stored, "a secret reached security_events"
        assert value not in logged, "a secret reached the log"

    unknown = [
        e for e in events if e["type"] == "LOGIN_FAILED" and e["user_id"] is None
    ]  # the unknown e-mail: no user, a reason code only
    assert len(unknown) == 1
    assert unknown[0]["reason_code"]
    assert unknown[0]["device_id"] is None
    assert all("@" not in str(value) for e in events for value in e.values())
