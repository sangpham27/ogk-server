"""Revoke and removal close the device's open commands in their own transaction (tasks T379,
T380, T166; FR-119; spec US6.3; research R-76, clarified 2026-12-13).

``devices`` calls the in-transaction port ``DeviceDeactivationStep`` from every use case that
moves a device out of ``ACTIVE`` (parent revoke, parent removal, refresh-reuse revocation),
before commit; ``commands`` binds a step that stores every open command ``EXPIRED`` with
``closed_origin`` ``DEVICE_REVOKED`` or ``DEVICE_REMOVED``. A revoke that rolls back closes
nothing. The after-commit ports (the ``4403`` close, ``DeviceLifecycleListener``) are unchanged.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API
from tests.api.commands.conftest import issue
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    audit_entries,
    device_status,
    enroll_new,
    refresh,
    remove,
    revoke,
    rotated,
)
from tests.integration.commands.conftest import command_row
from tests.ws.conftest import WS
from tests.ws.test_command_delivery import collect, deliveries

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-119")]

STORED = "%Y-%m-%dT%H:%M:%S.%fZ"


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


def bearer(device: EnrolledDevice) -> dict[str, str]:
    return {"Authorization": f"Bearer {device.access_token}"}


def open_commands(client: TestClient, home: Household, device: EnrolledDevice) -> dict[str, str]:
    """One command in each open status, and one already EXECUTED."""
    ids = {}
    for name, kind in (("executed", "UNLOCK"), ("pending", "GRANT_EXTRA_TIME")):
        ids[name] = issue(client, home.session, device.device_id, kind).json()["id"]
    base = f"{API}/device/commands/{ids['executed']}"
    done = {"outcome": "EXECUTED", "executed_at": "2026-11-29T08:00:01.000Z"}
    assert client.post(f"{base}/results", json=done, headers=bearer(device)).status_code == 200
    ids["acknowledged"] = issue(client, home.session, device.device_id, "GRANT_EXTRA_TIME").json()[
        "id"
    ]
    ack = f"{API}/device/commands/{ids['acknowledged']}/acknowledgements"
    assert client.post(ack, headers=bearer(device)).status_code == 200
    ids["delivered"] = issue(client, home.session, device.device_id, "LOCK").json()["id"]
    return ids


def mark_delivered(db: sqlite3.Connection, command_id: str) -> None:
    db.execute(
        "UPDATE remote_commands SET status = 'DELIVERED', delivered_at = created_at WHERE id = ?",
        (command_id,),
    )


def assert_closed(db: sqlite3.Connection, ids: dict[str, str], origin: str, at: str) -> None:
    for name in ("pending", "delivered", "acknowledged"):
        row = command_row(db, ids[name])
        assert (row["status"], row["closed_origin"], row["completed_at"]) == (
            "EXPIRED",
            origin,
            at,
        ), name
    assert command_row(db, ids["executed"])["status"] == "EXECUTED"  # terminal: untouched


# ----------------------------------------------------------------------------- closure
@pytest.mark.parametrize(
    ("action", "origin"), [(revoke, "DEVICE_REVOKED"), (remove, "DEVICE_REMOVED")]
)
def test_a_parent_revoke_or_removal_closes_the_open_commands(  # noqa: PLR0917 - fixtures
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    action: Any,
    origin: str,
) -> None:
    ids = open_commands(bclient, home, device)
    mark_delivered(db, ids["delivered"])
    fake_clock.advance(seconds=30)
    assert action(bclient, home, device.device_id).status_code in {200, 204}
    assert_closed(db, ids, origin, fake_clock.now().strftime(STORED))


def test_a_refresh_reuse_revocation_closes_the_open_commands(
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
) -> None:
    ids = open_commands(bclient, home, device)
    mark_delivered(db, ids["delivered"])
    rotated(device, refresh(bclient, device, key=str(uuid.uuid4())))
    fake_clock.advance(seconds=30)
    reused = refresh(bclient, device, key=str(uuid.uuid4()))  # the old refresh token again
    assert reused.status_code in {401, 403}, reused.text
    assert device_status(db, device.device_id) == "REVOKED"
    assert_closed(db, ids, "DEVICE_REVOKED", fake_clock.now().strftime(STORED))


def test_a_revoke_that_rolls_back_closes_nothing_and_keeps_the_socket(  # noqa: PLR0917 - fixtures
    business_app: Any,
    bclient: TestClient,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    fake_clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = open_commands(bclient, home, device)
    devices = business_app.state.container.business.devices
    real = devices.ctx.deactivation
    ran: list[tuple[str, str]] = []

    class Recording:
        def on_deactivation(self, uow: Any, device_id: uuid.UUID, origin: str) -> None:
            real.on_deactivation(uow, device_id, origin)
            ran.append((str(device_id), origin))

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the audit write failed")

    def states() -> dict[str, tuple[str, str | None]]:
        rows = {name: command_row(db, cid) for name, cid in ids.items()}
        return {name: (row["status"], row["closed_origin"]) for name, row in rows.items()}

    object.__setattr__(devices.ctx, "deactivation", Recording())
    try:
        with bclient.websocket_connect(WS, headers=bearer(device)) as ws:
            assert ws.receive_json()["type"] == "hello"
            assert len(deliveries(collect(ws, fake_clock))) == 2  # the PENDING grant and LOCK
            before = states()
            monkeypatch.setattr(devices.ctx.audit, "record_household_change", fail)
            with TestClient(
                business_app, base_url="https://testserver", raise_server_exceptions=False
            ) as raw:
                assert revoke(raw, home, device.device_id).status_code == 500
            monkeypatch.undo()
            assert collect(ws, fake_clock) == []  # still open and served: no 4403
    finally:
        object.__setattr__(devices.ctx, "deactivation", real)
    assert ran == [(device.device_id, "DEVICE_REVOKED")]  # the step ran inside the transaction
    assert device_status(db, device.device_id) == "ACTIVE"
    assert states() == before  # statuses and closed_origin unchanged


# ----------------------------------------------------------------------------- regression
def test_the_revoke_audit_record_is_unchanged(
    bclient: TestClient, home: Household, device: EnrolledDevice, db: sqlite3.Connection
) -> None:
    issue(bclient, home.session, device.device_id, "LOCK")
    assert revoke(bclient, home, device.device_id).status_code == 200
    (entry,) = audit_entries(db, "DEVICE_REVOKED")
    assert (entry["actor_type"], entry["target_type"]) == ("PARENT", "DEVICE")
    assert json.loads(entry["previous_value"]) == {"status": "ACTIVE"}
    assert json.loads(entry["new_value"]) == {"status": "REVOKED"}
