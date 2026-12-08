"""Revocation ports (tasks T086; research R-33, D1; FR-022).

Revoking or removing a device, by the parent or after refresh reuse, calls the consumer-owned
ports once the transaction has committed, each exactly once with the device id:

- ``DeviceConnectionTerminator``: closes the device's WebSocket with 4403. The gateway adapter
  arrives with User Story 3 (T122); until then a no-op is bound.
- ``DeviceLifecycleListener``: lets commands and privacy end their open work (T166, T192).

After a rollback neither is called. The fakes read the database when called, which shows the
change was already committed.
"""

from __future__ import annotations

import contextlib
import dataclasses
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.devices.application.services import DevicesServices
from ogk.shared.domain.audit_context import AuditContext
from ogk.shared.domain.errors import Conflict
from ogk.shared.domain.value_objects import ParentScope
from tests.api.devices.conftest import (
    EnrolledDevice,
    Household,
    device_status,
    enroll_new,
    refresh,
    rotated,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-022")]


class Recorder:
    """A fake for both ports that notes each call and the device status it sees.

    Callbacks may run on the event loop's thread, so each call opens its own connection.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self.calls: list[tuple[str, uuid.UUID, str]] = []

    def _status(self, device_id: uuid.UUID) -> str:
        with contextlib.closing(sqlite3.connect(self._path)) as db:
            return device_status(db, str(device_id))

    def terminate(self, device_id: uuid.UUID) -> None:
        self.calls.append(("terminate", device_id, self._status(device_id)))

    def device_deactivated(self, device_id: uuid.UUID) -> None:
        self.calls.append(("deactivated", device_id, self._status(device_id)))


@pytest.fixture
def ports(migrated_db: Path) -> Recorder:
    return Recorder(migrated_db)


@pytest.fixture
def services(business_app: Any, ports: Recorder) -> DevicesServices:
    devices: DevicesServices = business_app.state.container.business.devices
    return DevicesServices(dataclasses.replace(devices.ctx, terminator=ports, lifecycle=ports))


@pytest.fixture
def device(bclient: TestClient, home: Household) -> EnrolledDevice:
    return enroll_new(bclient, home)


def parent(home: Household) -> tuple[ParentScope, AuditContext]:
    return ParentScope(home.session.user_id), AuditContext(
        actor_user_id=home.session.user_id, actor_role="PARENT", source_ip="203.0.113.7"
    )


@pytest.mark.parametrize(("action", "status"), [("revoke", "REVOKED"), ("remove", "REMOVED")])
def test_a_parent_change_calls_each_port_once_after_commit(
    services: DevicesServices,
    *,
    ports: Recorder,
    home: Household,
    device: EnrolledDevice,
    action: str,
    status: str,
) -> None:
    scope, audit = parent(home)
    use_case = services.revoke if action == "revoke" else services.remove
    use_case.execute(scope, audit, uuid.UUID(device.device_id))

    device_id = uuid.UUID(device.device_id)
    assert sorted(ports.calls) == [
        ("deactivated", device_id, status),
        ("terminate", device_id, status),
    ]


def test_revocation_after_refresh_reuse_calls_each_port_once(
    business_app: Any,
    services: DevicesServices,
    ports: Recorder,
    device: EnrolledDevice,
) -> None:
    with TestClient(_app_with(business_app, services), base_url="https://testserver") as client:
        rotated(device, refresh(client, device))
        assert refresh(client, device).status_code == 401

    device_id = uuid.UUID(device.device_id)
    assert sorted(ports.calls) == [
        ("deactivated", device_id, "REVOKED"),
        ("terminate", device_id, "REVOKED"),
    ]


@pytest.mark.parametrize("action", ["revoke", "remove"])
def test_nothing_is_called_after_a_rollback(
    services: DevicesServices,
    *,
    ports: Recorder,
    home: Household,
    device: EnrolledDevice,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    def fail(*_: Any, **__: Any) -> None:
        raise RuntimeError("audit store unavailable")

    monkeypatch.setattr(services.ctx.audit, "record_household_change", fail)
    scope, audit = parent(home)
    use_case = services.revoke if action == "revoke" else services.remove
    with pytest.raises(RuntimeError, match="audit store unavailable"):
        use_case.execute(scope, audit, uuid.UUID(device.device_id))

    assert ports.calls == []
    assert device_status(db, device.device_id) == "ACTIVE"


def test_a_refused_change_calls_nothing(
    services: DevicesServices, ports: Recorder, home: Household, device: EnrolledDevice
) -> None:
    scope, audit = parent(home)
    services.revoke.execute(scope, audit, uuid.UUID(device.device_id))
    ports.calls.clear()
    with pytest.raises(Conflict) as refused:
        services.revoke.execute(scope, audit, uuid.UUID(device.device_id))
    assert refused.value.code == "CONFLICT"
    assert ports.calls == []


def _app_with(app: Any, services: DevicesServices) -> Any:
    """The application with ``services`` behind its device routes (refresh reuse path)."""
    from ogk.main import create_app  # noqa: PLC0415

    container = app.state.container
    business = dataclasses.replace(container.business, devices=services)
    return create_app(
        container.settings, dataclasses.replace(container, business=business), start_jobs=False
    )
